from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import and_, or_

from app.models import (
    ExchangeRate,
    Expense,
    InventoryMovement,
    Invoice,
    InvoicePayment,
    InvoicePaymentReversal,
    InvoicePaymentRefund,
    Product,
    Purchase,
    db,
)
from app.services.bcv_service import effective_rate_for_day, require_report_rates_available
from app.services.common import FOUR_PLACES, money
from app.services.common import business_midnight_utc, business_today
from app.services.purchases import list_purchases
from app.services.sales import list_invoices


def parse_date_range(start, end):
    try:
        start_day = date.fromisoformat(str(start))
        end_day = date.fromisoformat(str(end))
    except ValueError:
        raise ValueError("Selecciona fechas válidas para el período.") from None
    if start_day > end_day:
        raise ValueError("La fecha inicial no puede ser posterior a la fecha final.")
    if end_day > business_today():
        raise ValueError("La fecha final no puede estar en el futuro.")
    return start_day, end_day


def _dt(day):
    return business_midnight_utc(day)


def inventory_snapshot(as_of):
    end = _dt(as_of + timedelta(days=1))
    products = db.session.scalars(db.select(Product).order_by(Product.name)).all()
    movements = db.session.scalars(
        db.select(InventoryMovement)
        .where(InventoryMovement.occurred_at < end)
        .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
    ).all()
    rate = effective_rate_for_day(as_of)
    by_code = {product.code: [] for product in products}
    for movement in movements:
        if movement.product_code in by_code:
            by_code[movement.product_code].append(movement)
    rows = []
    for product in products:
        stock = Decimal("0")
        average_cost = Decimal("0")
        has_cost_history = False
        for movement in by_code[product.code]:
            if movement.kind == "APERTURA":
                stock += movement.quantity
                average_cost = movement.unit_cost
                has_cost_history = True
            elif movement.kind == "COMPRA":
                next_stock = stock + movement.quantity
                if next_stock > 0:
                    average_cost = (
                        (average_cost * stock + movement.unit_cost * movement.quantity) / next_stock
                    ).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)
                    has_cost_history = True
                stock = next_stock
            else:
                stock += movement.quantity
        if not has_cost_history:
            average_cost = product.cost
        cost_total = money(average_cost * stock)
        sale_total = money(product.price * stock)
        if not product.active and stock == 0:
            continue
        rows.append({
            "code": product.code,
            "name": product.name,
            "category": product.category,
            "unit": product.unit,
            "stock": stock,
            "minimum": product.minimum,
            "cost": average_cost,
            "cost_total": cost_total,
            "cost_total_bs": money(cost_total * rate) if rate else None,
            "price": product.price,
            "sale_total": sale_total,
            "sale_total_bs": money(sale_total * rate) if rate else None,
        })
    return {"date": as_of.isoformat(), "rate": rate, "products": rows}


def _expense_rows(start, end):
    return db.session.scalars(
        db.select(Expense).where(
            Expense.date >= _dt(start),
            Expense.date < _dt(end + timedelta(days=1)),
        ).order_by(Expense.date.desc())
    ).all()


def _inventory_event_rows(start, end):
    start_at = _dt(start)
    end_at = _dt(end + timedelta(days=1))
    rows = db.session.execute(
        db.select(InventoryMovement, Product)
        .join(Product, InventoryMovement.product_code == Product.code)
        .where(
            InventoryMovement.occurred_at >= start_at,
            InventoryMovement.occurred_at < end_at,
        )
        .order_by(InventoryMovement.occurred_at, InventoryMovement.id)
    ).all()
    balances = {}
    enriched = []
    for movement, product in rows:
        balances[movement.product_code] = (
            balances.get(movement.product_code, Decimal("0")) + movement.quantity
        )
        enriched.append({
            "id": movement.id,
            "date": movement.occurred_at,
            "type": movement.kind,
            "product": product.name,
            "product_code": product.code,
            "reference": movement.reference,
            "quantity": movement.quantity,
            "balance": balances[movement.product_code],
            "note": movement.note,
        })
    return [{
        **row,
        "event_date": row["date"].strftime("%Y-%m-%d %H:%M"),
        "kind": row["type"],
        "name": row["product"],
    } for row in reversed(enriched)]


def financial_metrics(start, end):
    after_end = _dt(end + timedelta(days=1))
    invoices = db.session.scalars(
        db.select(Invoice).where(
            Invoice.issued_at >= _dt(start),
            Invoice.issued_at < after_end,
        )
    ).all()
    voided_invoices = db.session.scalars(
        db.select(Invoice).where(
            Invoice.status == "ANULADA",
            Invoice.voided_at >= _dt(start),
            Invoice.voided_at < after_end,
        )
    ).all()
    active_invoices = [invoice for invoice in invoices if invoice.status == "EMITIDA"]
    sales_total = sum((invoice.total for invoice in invoices), Decimal("0")) - sum(
        (invoice.total for invoice in voided_invoices),
        Decimal("0"),
    )
    cogs = sum(
        (item.quantity * item.unit_cost for invoice in invoices for item in invoice.items),
        Decimal("0"),
    ) - sum(
        (item.quantity * item.unit_cost for invoice in voided_invoices for item in invoice.items),
        Decimal("0"),
    )
    cash_collected = Decimal("0")
    payments_by_method = {}
    payments = db.session.scalars(
        db.select(InvoicePayment).where(
            InvoicePayment.validation_status == "VALIDADO",
            InvoicePayment.paid_at >= _dt(start),
            InvoicePayment.paid_at < after_end,
        )
    ).all()
    for payment in payments:
        cash_collected += payment.equivalent_usd
        payments_by_method[payment.method] = (
            payments_by_method.get(payment.method, Decimal("0")) + payment.equivalent_usd
        )
    refunds = db.session.scalars(
        db.select(InvoicePaymentRefund)
        .join(InvoicePaymentReversal)
        .where(
            InvoicePaymentRefund.refunded_at >= _dt(start),
            InvoicePaymentRefund.refunded_at < after_end,
        )
    ).all()
    for refund in refunds:
        reversal = refund.reversal
        cash_collected -= reversal.equivalent_usd
        payments_by_method[reversal.method] = (
            payments_by_method.get(reversal.method, Decimal("0")) - reversal.equivalent_usd
        )

    purchases = db.session.scalars(
        db.select(Purchase).where(Purchase.date >= _dt(start), Purchase.date < after_end)
    ).all()
    purchase_total = sum((item.total for item in purchases), Decimal("0"))
    expenses = _expense_rows(start, end)
    expense_total = sum((item.amount for item in expenses), Decimal("0"))
    shrinkage_movements = db.session.scalars(
        db.select(InventoryMovement).where(
            InventoryMovement.kind == "MERMA",
            InventoryMovement.occurred_at >= _dt(start),
            InventoryMovement.occurred_at < after_end,
        )
    ).all()
    shrinkage_total = sum(
        (abs(item.quantity) * item.unit_cost for item in shrinkage_movements),
        Decimal("0"),
    )
    cash_paid = purchase_total + expense_total
    for purchase in purchases:
        payments_by_method[purchase.payment_method] = payments_by_method.get(purchase.payment_method, Decimal("0")) - purchase.total
    for expense in expenses:
        payments_by_method[expense.method] = payments_by_method.get(expense.method, Decimal("0")) - expense.amount

    return {
        "sales": money(sales_total),
        "cogs": money(cogs),
        "gross_profit": money(sales_total - cogs),
        "purchases": money(purchase_total),
        "expenses": money(expense_total),
        "shrinkages": money(shrinkage_total),
        "operating_profit": money(sales_total - cogs - expense_total - shrinkage_total),
        "collected": money(cash_collected),
        "paid": money(cash_paid),
        "cash_flow": money(cash_collected - cash_paid),
        "average_sale": money(sales_total / len(active_invoices)) if active_invoices else Decimal("0"),
        "payment_methods": payments_by_method,
        "invoice_count": len(active_invoices),
    }


def dashboard_data():
    today = business_today()
    start = today.replace(day=1)
    metrics = financial_metrics(start, today)
    inventory = inventory_snapshot(today)
    low_stock = [
        product for product in inventory["products"]
        if product["stock"] <= product["minimum"]
    ][:8]
    invoices = list_invoices(_dt(start), _dt(today + timedelta(days=1)), include_voided=False, limit=6)
    payments = {}
    after_today = _dt(today + timedelta(days=1))
    for payment in db.session.scalars(
        db.select(InvoicePayment).where(
            InvoicePayment.validation_status == "VALIDADO",
            InvoicePayment.paid_at >= _dt(start),
            InvoicePayment.paid_at < after_today,
        )
    ).all():
        payments[payment.method] = payments.get(payment.method, Decimal("0")) + payment.equivalent_usd
    for refund in db.session.scalars(
        db.select(InvoicePaymentRefund)
        .join(InvoicePaymentReversal)
        .where(
            InvoicePaymentRefund.refunded_at >= _dt(start),
            InvoicePaymentRefund.refunded_at < after_today,
        )
    ).all():
        reversal = refund.reversal
        payments[reversal.method] = payments.get(reversal.method, Decimal("0")) - reversal.equivalent_usd
    total_collected = sum(payments.values(), Decimal("0"))
    percentages = {
        name: (amount / total_collected * 100 if total_collected > 0 else Decimal("0"))
        for name, amount in payments.items()
    }
    return {
        "metrics": metrics,
        "inventory": inventory,
        "low_stock": low_stock,
        "invoices": invoices,
        "payment_percentages": percentages,
        "payment_distribution": payments,
        "payment_total": total_collected,
        "month_start": start,
        "today": today,
    }


def build_report(start, end):
    start_day, end_day = parse_date_range(start, end)
    require_report_rates_available(start_day, end_day)
    after_end = _dt(end_day + timedelta(days=1))
    report_invoices = list_invoices(_dt(start_day), after_end, include_voided=True)
    payment_rows = db.session.execute(
        db.select(InvoicePayment, Invoice)
        .join(Invoice, Invoice.number == InvoicePayment.invoice_number)
        .where(
            InvoicePayment.paid_at >= _dt(start_day),
            InvoicePayment.paid_at < after_end,
        )
        .order_by(InvoicePayment.paid_at, InvoicePayment.id)
    ).all()
    report_payments = [{
        "id": payment.id,
        "date": payment.paid_at.strftime("%Y-%m-%d %H:%M"),
        "invoice_number": payment.invoice_number,
        "customer": invoice.customer,
        "method": payment.method,
        "amount": payment.amount,
        "currency": "Bs." if payment.currency == "VES" else "USD",
        "equivalent_usd": payment.equivalent_usd,
        "reference": payment.reference,
        "status": payment.validation_status,
    } for payment, invoice in payment_rows]
    purchases = list_purchases(_dt(start_day), after_end)
    expenses = [{
        "date": row.date.strftime("%Y-%m-%d"),
        "concept": row.concept,
        "category": row.category,
        "method": row.method,
        "amount": row.amount,
    } for row in _expense_rows(start_day, end_day)]
    inventory = inventory_snapshot(end_day)
    inventory_events = _inventory_event_rows(start_day, end_day)
    rates = db.session.scalars(
        db.select(ExchangeRate)
        .where(ExchangeRate.date >= start_day, ExchangeRate.date <= end_day)
        .order_by(ExchangeRate.date, ExchangeRate.created_at, ExchangeRate.id)
    ).all()
    payment_reversals = db.session.scalars(
        db.select(InvoicePaymentReversal)
        .outerjoin(InvoicePaymentRefund)
        .where(
            or_(
                and_(
                    InvoicePaymentReversal.reversed_at >= _dt(start_day),
                    InvoicePaymentReversal.reversed_at < after_end,
                ),
                InvoicePaymentRefund.id.is_(None),
                and_(
                    InvoicePaymentRefund.refunded_at >= _dt(start_day),
                    InvoicePaymentRefund.refunded_at < after_end,
                ),
            )
        )
        .order_by(InvoicePaymentReversal.reversed_at, InvoicePaymentReversal.id)
    ).unique().all()
    metrics = financial_metrics(start_day, end_day)
    issued_invoices = db.session.scalars(
        db.select(Invoice).where(
            Invoice.issued_at >= _dt(start_day),
            Invoice.issued_at < after_end,
        )
    ).all()
    voided_invoices = db.session.scalars(
        db.select(Invoice).where(
            Invoice.status == "ANULADA",
            Invoice.voided_at >= _dt(start_day),
            Invoice.voided_at < after_end,
        )
    ).all()
    sales_total = metrics["sales"]
    sales_total_bs = sum((item.total_bs for item in issued_invoices), Decimal("0")) - sum(
        (item.total_bs for item in voided_invoices),
        Decimal("0"),
    )
    purchase_total = sum((item["total"] for item in purchases), Decimal("0"))
    purchase_total_bs = sum((item["total_bs"] for item in purchases), Decimal("0"))
    return {
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "sales": report_invoices,
        "payments": report_payments,
        "payment_reversals": [{
            "date": item.reversed_at,
            "invoice_number": item.invoice_number,
            "payment_id": item.payment_id,
            "method": item.method,
            "amount": item.amount,
            "currency": item.currency,
            "equivalent_usd": item.equivalent_usd,
            "reference": item.reference,
            "reason": item.reason,
            "created_by": item.creator.full_name if item.creator else "",
            "status": "REEMBOLSADO" if item.refund else "PENDIENTE",
            "refund_date": item.refund.refunded_at if item.refund else None,
            "refund_reference": item.refund.reference if item.refund else "",
            "refunded_by": item.refund.creator.full_name if item.refund and item.refund.creator else "",
        } for item in payment_reversals],
        "purchases": purchases,
        "expenses": expenses,
        "sales_total": money(sales_total),
        "sales_total_bs": money(sales_total_bs),
        "purchases_total": money(purchase_total),
        "purchases_total_bs": money(purchase_total_bs),
        "inventory": inventory,
        "inventory_events": inventory_events,
        "rates": [{
            "rate_date": row.date.isoformat(),
            "rate": row.usd_to_ves,
            "source": row.source,
        } for row in rates],
        "metrics": metrics,
    }
