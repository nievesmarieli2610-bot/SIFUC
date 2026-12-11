from datetime import datetime
from decimal import Decimal

from app.models import (
    CashClosing,
    CashClosingCount,
    Expense,
    InvoicePayment,
    InvoicePaymentReversal,
    InvoicePaymentRefund,
    Purchase,
    db,
    PAYMENT_METHODS,
)
from app.services.audit import record_event
from app.services.common import business_midnight_utc, business_today, money, utc_now
from app.services.sales import next_document


def _open_period():
    last = db.session.scalar(
        db.select(CashClosing).where(CashClosing.status == "CONFIRMADO")
        .order_by(CashClosing.period_end.desc(), CashClosing.id.desc())
        .limit(1)
    )
    return last.period_end if last and last.period_end else business_midnight_utc(business_today())


def _expected_for_period(start, end):
    """Compute expected cash balance per payment method for a period.

    Formula per method (same currency as the method):
      expected = opening_fund (applied by caller for cash methods)
               + validated sales payments (InvoicePayment VALIDADO, by paid_at)
               - manual refunds actually paid (InvoicePaymentRefund, by refunded_at)
               - purchases paid by that method (by purchase date)
               - expenses paid by that method (by expense date)

    Notes:
    - POR_VALIDAR payments are excluded until validated.
    - Invoice void creates reversals for validated payments, but cash impact is
      recorded only when a manual refund is registered (refund row). Pending
      reversals do not reduce expected cash.
    - Expected may be negative when outflows exceed inflows+opening (deficit).
      This is reported, not silently clamped, but physical counted amounts cannot be negative.
    """
    currencies = {
        method: ("VES" if method in {"Efectivo Bs", "Pago Móvil", "Transferencia"} else "USD")
        for method in PAYMENT_METHODS
    }
    totals = {method: Decimal("0") for method in PAYMENT_METHODS}

    payments = db.session.scalars(
        db.select(InvoicePayment).where(
            InvoicePayment.validation_status == "VALIDADO",
            InvoicePayment.paid_at >= start,
            InvoicePayment.paid_at <= end,
        )
    ).all()
    for payment in payments:
        if payment.method in totals:
            totals[payment.method] += money(payment.amount)

    refunds = db.session.scalars(
        db.select(InvoicePaymentRefund)
        .join(InvoicePaymentReversal)
        .where(
            InvoicePaymentRefund.refunded_at >= start,
            InvoicePaymentRefund.refunded_at <= end,
        )
    ).all()
    for refund in refunds:
        reversal = refund.reversal
        if reversal and reversal.method in totals:
            totals[reversal.method] -= money(reversal.amount)

    purchases = db.session.scalars(
        db.select(Purchase).where(Purchase.date >= start, Purchase.date <= end)
    ).all()
    for purchase in purchases:
        if purchase.payment_method in totals:
            amount = money(purchase.total_bs) if purchase.payment_method == "Efectivo Bs" else money(purchase.total)
            totals[purchase.payment_method] -= amount

    expenses = db.session.scalars(
        db.select(Expense).where(Expense.date >= start, Expense.date <= end)
    ).all()
    for expense in expenses:
        if expense.method in totals:
            amount = money(expense.amount * expense.rate) if expense.method == "Efectivo Bs" else money(expense.amount)
            totals[expense.method] -= amount

    # Normalize -0.00
    for method in totals:
        totals[method] = money(totals[method])
    return totals, currencies


def _apply_opening(expected, opening_usd, opening_bs):
    expected["Efectivo USD"] = money(expected.get("Efectivo USD", Decimal("0")) + money(opening_usd))
    expected["Efectivo Bs"] = money(expected.get("Efectivo Bs", Decimal("0")) + money(opening_bs))
    return expected


def cash_overview():
    period_start = _open_period()
    draft = db.session.scalar(
        db.select(CashClosing)
        .where(CashClosing.period_start == period_start, CashClosing.status == "BORRADOR")
        .order_by(CashClosing.id.desc())
        .limit(1)
    )
    period_end = utc_now()
    expected, currencies = _expected_for_period(period_start, period_end)
    opening_usd = money(draft.opening_usd) if draft else Decimal("0.00")
    opening_bs = money(draft.opening_bs) if draft else Decimal("0.00")
    _apply_opening(expected, opening_usd, opening_bs)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "draft": draft,
        "opening_usd": opening_usd,
        "opening_bs": opening_bs,
        "expected": expected,
        "currencies": currencies,
        "history": list(db.session.scalars(
            db.select(CashClosing).where(CashClosing.status == "CONFIRMADO")
            .order_by(CashClosing.period_end.desc()).limit(20)
        ).all()),
    }


def _get_or_create_draft(actor_id):
    period_start = _open_period()
    draft = db.session.execute(
        db.select(CashClosing)
        .where(CashClosing.period_start == period_start, CashClosing.status == "BORRADOR")
        .with_for_update()
    ).scalar_one_or_none()
    if draft:
        return draft
    number = next_document(db.session, "cierres", "Z")
    draft = CashClosing(
        number=number,
        period_start=period_start,
        status="BORRADOR",
        opening_usd=Decimal("0"),
        opening_bs=Decimal("0"),
        observations="",
        created_by=actor_id,
    )
    db.session.add(draft)
    db.session.flush()
    return draft


def save_draft(payload, actor_id):
    opening_usd = money(payload.get("opening_usd", "0"))
    opening_bs = money(payload.get("opening_bs", "0"))
    if opening_usd < 0 or opening_bs < 0:
        raise ValueError("El fondo inicial no puede ser negativo.")
    try:
        draft = _get_or_create_draft(actor_id)
        draft.opening_usd = opening_usd
        draft.opening_bs = opening_bs
        draft.observations = str(payload.get("observations") or "").strip()[:500]
        expected, currencies = _expected_for_period(draft.period_start, utc_now())
        _apply_opening(expected, opening_usd, opening_bs)
        supplied_counts = payload.get("counts") or {}
        if not isinstance(supplied_counts, dict):
            raise ValueError("Incluye montos válidos para cada método de pago.")
        stored_counts = {item.method: item for item in draft.counts}
        for method in PAYMENT_METHODS:
            expected_amount = money(expected[method])
            if method in supplied_counts:
                raw_count = supplied_counts.get(method)
            else:
                # Default to expected when non-negative; deficit (negative expected)
                # cannot be physically counted as negative.
                raw_count = expected_amount if expected_amount >= 0 else Decimal("0.00")
            counted = money(raw_count)
            if counted < 0:
                raise ValueError("El monto contado no puede ser negativo.")
            difference = money(counted - expected_amount)
            row = stored_counts.get(method)
            if row is None:
                draft.counts.append(CashClosingCount(
                    method=method,
                    currency=currencies[method],
                    expected=money(expected[method]),
                    counted=counted,
                    difference=difference,
                ))
            else:
                row.expected = money(expected[method])
                row.counted = counted
                row.difference = difference
        record_event("caja", "borrador_caja_guardado", draft.number, actor=actor_id)
        db.session.commit()
        return draft.number
    except Exception:
        db.session.rollback()
        raise


def confirm_closing(payload, actor_id):
    counts = payload.get("counts")
    if not isinstance(counts, dict):
        raise ValueError("Incluye el conteo por cada método de pago.")
    try:
        draft = _get_or_create_draft(actor_id)
        end = utc_now()
        expected, currencies = _expected_for_period(draft.period_start, end)
        _apply_opening(expected, draft.opening_usd, draft.opening_bs)
        observations = str(payload.get("observations") or "").strip()[:500]
        any_difference = False
        cash_counts = []
        for method in PAYMENT_METHODS:
            expected_amount = money(expected[method])
            # Missing count is treated as 0.00 (not as expected) to avoid hiding shortages.
            counted = money(counts.get(method, "0"))
            if counted < 0:
                raise ValueError("El monto contado no puede ser negativo.")
            difference = money(counted - expected_amount)
            any_difference = any_difference or difference != 0
            cash_counts.append({
                "method": method,
                "currency": currencies[method],
                "expected": money(expected[method]),
                "counted": counted,
                "difference": difference,
            })
        if any_difference and not observations:
            raise ValueError("Las observaciones son obligatorias si hay sobrante o faltante.")
        if draft.status != "BORRADOR":
            raise ValueError("El corte ya está cerrado.")
        stored_counts = {item.method: item for item in draft.counts}
        for item in cash_counts:
            row = stored_counts.get(item["method"])
            if row is None:
                draft.counts.append(CashClosingCount(**item))
            else:
                row.currency = item["currency"]
                row.expected = item["expected"]
                row.counted = item["counted"]
                row.difference = item["difference"]
        db.session.flush()
        draft.status = "CONFIRMADO"
        draft.period_end = end
        draft.observations = observations
        draft.confirmed_by = actor_id
        record_event("caja", "cierre_caja_confirmado", f"{draft.number} · {observations}", actor=actor_id)
        db.session.commit()
        return draft
    except Exception:
        db.session.rollback()
        raise


def closing_data(closing):
    return {
        "number": closing.number,
        "period_start": closing.period_start,
        "period_end": closing.period_end,
        "status": closing.status,
        "observations": closing.observations,
        "counts": [{
            "method": count.method,
            "currency": count.currency,
            "expected": count.expected,
            "counted": count.counted,
            "difference": count.difference,
        } for count in closing.counts],
    }
