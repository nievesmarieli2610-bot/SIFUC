from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

from flask import current_app

from app.models import (
    Company,
    InventoryMovement,
    Invoice,
    InvoiceItem,
    InvoicePayment,
    InvoicePaymentReversal,
    InvoicePaymentRefund,
    Product,
    ProductPresentation,
    Sequence,
    db,
    PAYMENT_METHODS,
)
from app.services.audit import record_event
from app.services.bcv_service import current_rate, effective_rate_for_day
from app.services.common import (
    CENT,
    business_today,
    decimal_value,
    money,
    product_stock_base_units,
    quantity,
    set_product_stock_base_units,
    utc_now,
)
from app.services.validators import strict_integer


def next_document(session, name, prefix):
    session.execute(
        db.text("INSERT IGNORE INTO secuencias (name, value) VALUES (:name, 0)"),
        {"name": name},
    )
    sequence = session.execute(
        db.select(Sequence).where(Sequence.name == name).with_for_update()
    ).scalar_one()
    sequence.value += 1
    return f"{prefix}-{sequence.value:06d}"


def get_exact_rate(day):
    return effective_rate_for_day(day)


def _validate_payments(payload, total, rate):
    raw_payments = payload.get("payments", [])
    if not isinstance(raw_payments, list) or len(raw_payments) > 5:
        raise ValueError("El comprobante admite hasta cinco abonos iniciales.")
    payments = []
    paid_usd = Decimal("0")
    for raw in raw_payments:
        if not isinstance(raw, dict):
            raise ValueError("Hay un método de pago con formato inválido.")
        method = str(raw.get("method", "")).strip()
        if method not in PAYMENT_METHODS:
            raise ValueError("Selecciona un método de pago válido.")
        amount = decimal_value(raw.get("amount"), "Monto pagado", minimum=Decimal("0"))
        if amount == 0:
            continue
        currency = "VES" if method in {"Efectivo Bs", "Pago Móvil", "Transferencia"} else "USD"
        equivalent = money(amount / rate) if currency == "VES" else money(amount)
        reference = str(raw.get("reference") or "").strip()[:80]
        if method in {"Pago Móvil", "Transferencia"} and not reference:
            raise ValueError(f"El método {method} requiere una referencia.")
        payments.append({
            "method": method,
            "amount": money(amount),
            "currency": currency,
            "equivalent_usd": equivalent,
            "rate": rate,
            "reference": reference,
            "paid_at": utc_now(),
            "validation_status": "POR_VALIDAR" if method == "Pago Móvil" else "VALIDADO",
            "validated_at": None if method == "Pago Móvil" else utc_now(),
        })
        paid_usd += equivalent
    if money(paid_usd) > total:
        raise ValueError(f"Los abonos no pueden superar el total de ${total:,.2f} USD.")
    return payments


def _parse_optional_date(value, field):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise ValueError(f"{field} debe tener formato AAAA-MM-DD.") from None


def create_invoice(payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del comprobante no son válidos.")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 60:
        raise ValueError("Agrega entre uno y 60 productos al comprobante.")
    quantities = {}
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise ValueError("Hay un producto con formato inválido.")
        code = str(raw.get("code", "")).strip()
        if not code:
            raise ValueError("Selecciona todos los productos del comprobante.")
        presentation_id = raw.get("presentation_id")
        presentation = None
        presentation_quantity = strict_integer(raw.get("quantity"), "Cantidad", minimum=1)
        if presentation_id is not None:
            presentation_id = strict_integer(presentation_id, "Presentación", minimum=1)
            presentation = db.session.get(ProductPresentation, presentation_id)
            if presentation is None or presentation.product_code != code:
                raise ValueError("La presentación no pertenece al producto seleccionado.")
            if not presentation.is_active:
                raise ValueError("La presentación seleccionada no está activa.")
            base_quantity = presentation_quantity * presentation.conversion_factor
        else:
            base_quantity = presentation_quantity
            presentation_id = None
        quantities[code] = quantities.get(code, 0) + base_quantity

    try:
        products = {}
        for code in sorted(quantities):
            product = db.session.execute(
                db.select(Product).where(Product.code == code, Product.active.is_(True)).with_for_update()
            ).scalar_one_or_none()
            if product is None:
                raise ValueError(f"El producto {code} no está disponible.")
            available_base = product_stock_base_units(product)
            if available_base < quantities[code]:
                raise ValueError(f"Stock insuficiente de {product.name}: disponible {available_base} unidades base.")
            products[code] = product

        rate = get_exact_rate(business_today())
        if rate is None:
            rate = current_rate()
        if rate is None or rate <= 0:
            raise ValueError("No hay una tasa de cambio válida. Registra la tasa de hoy antes de emitir el comprobante.")

        invoice_items = []
        subtotal = Decimal("0")
        for raw in raw_items:
            product = products[str(raw["code"]).strip()]
            presentation_id = raw.get("presentation_id")
            presentation_quantity = strict_integer(raw["quantity"], "Cantidad", minimum=1)
            if presentation_id is not None:
                presentation_id = strict_integer(presentation_id, "Presentación", minimum=1)
                presentation = db.session.get(ProductPresentation, presentation_id)
                if presentation is None or presentation.product_code != product.code:
                    raise ValueError("La presentación no pertenece al producto seleccionado o no está activa.")
                if not presentation.is_active:
                    raise ValueError("La presentación seleccionada no está activa.")
                base_quantity = presentation_quantity * presentation.conversion_factor
            else:
                presentation = None
                base_quantity = presentation_quantity
            operative_price = presentation.price_usd if presentation else product.price
            if operative_price is None:
                raise ValueError("La presentación no tiene precio USD configurado.")
            line_total = money(operative_price * Decimal(presentation_quantity))
            unit_price = (
                (line_total / Decimal(base_quantity)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                if presentation
                else product.price
            )
            subtotal += line_total
            invoice_items.append({
                "product": product,
                "quantity": base_quantity,
                "presentation_id": presentation.id if presentation else None,
                "presentation_quantity": presentation_quantity,
                "base_quantity": base_quantity,
                "line_total": line_total,
                "unit_price": unit_price,
            })
        subtotal = money(subtotal)
        discount_raw = payload.get("discount", "0")
        discount_type = str(payload.get("discount_type", "amount"))
        discount_value = decimal_value(discount_raw, "Descuento", minimum=Decimal("0"))
        if discount_type == "percentage":
            discount = money(subtotal * min(discount_value, Decimal("100")) / Decimal("100"))
        else:
            discount = min(money(discount_value), subtotal)
        total = money(subtotal - discount)
        payments = _validate_payments(payload, total, rate)
        customer_name = str(payload.get("customer") or "Consumidor final").strip()[:150]
        customer_phone = str(payload.get("customer_phone") or "").strip()[:50]
        if any(payment["method"] == "Pago Móvil" for payment in payments):
            if not customer_phone or customer_name.lower() == "consumidor final":
                raise ValueError("Para registrar Pago Móvil, indica el nombre y teléfono del comprador para el seguimiento.")

        invoice_number = next_document(db.session, "facturas", "CP")
        invoice = Invoice(
            number=invoice_number,
            issued_at=utc_now(),
            customer=customer_name,
            customer_phone=customer_phone,
            payment_due_date=_parse_optional_date(payload.get("payment_due_date"), "La fecha límite de pago"),
            subtotal=subtotal,
            discount=discount,
            total=total,
            total_bs=money(total * rate),
            rate=rate,
            status="EMITIDA",
            created_by=actor_id,
        )
        db.session.add(invoice)
        db.session.flush()
        stock_updates = []
        for item in invoice_items:
            product = item["product"]
            previous_base = product_stock_base_units(product)
            set_product_stock_base_units(
                product,
                max(0, previous_base - item["base_quantity"]),
            )
            db.session.add(InvoiceItem(
                invoice_number=invoice_number,
                product_code=product.code,
                product_name=product.name,
                quantity=Decimal(item["base_quantity"]),
                presentation_id=item["presentation_id"],
                presentation_quantity=item["presentation_quantity"],
                base_unit_delta=-item["base_quantity"],
                exchange_rate_snapshot=rate,
                unit_price=item["unit_price"],
                unit_cost=product.cost,
                line_total=item["line_total"],
            ))
            db.session.add(InventoryMovement(
                product_code=product.code,
                kind="VENTA",
                quantity=Decimal(-item["base_quantity"]),
                presentation_id=item["presentation_id"],
                presentation_quantity=item["presentation_quantity"],
                base_unit_delta=-item["base_quantity"],
                exchange_rate_snapshot=rate,
                unit_cost=product.cost,
                reference=invoice_number,
                note=f"Venta {invoice_number}",
                occurred_at=invoice.issued_at,
                user_id=actor_id,
            ))
            stock_updates.append({"code": product.code, "stock": product.stock})
        for payment in payments:
            if payment["validation_status"] == "VALIDADO":
                payment["validated_by"] = actor_id
            db.session.add(InvoicePayment(invoice_number=invoice_number, created_by=actor_id, **payment))
        record_event("facturacion", "comprobante_emitido", f"{invoice_number} · USD {total}", actor=actor_id)
        db.session.commit()
        return invoice, stock_updates
    except Exception:
        db.session.rollback()
        raise


def serialize_invoice(invoice):
    paid_total = money(sum(
        (item.equivalent_usd for item in invoice.payments if item.validation_status == "VALIDADO"),
        start=Decimal("0"),
    ))
    balance = money(max(Decimal("0"), invoice.total - paid_total))
    payment_status = "PAGADA" if balance == 0 else "PARCIAL" if paid_total > 0 else "PENDIENTE"
    payments = [{
        "id": item.id,
        "method": item.method,
        "amount": item.amount,
        "currency": "Bs." if item.currency == "VES" else "USD",
        "equivalent_usd": item.equivalent_usd,
        "reference": item.reference,
        "paid_at": item.paid_at.strftime("%Y-%m-%d %H:%M"),
        "validation_status": item.validation_status,
        "validated_at": item.validated_at.strftime("%Y-%m-%d %H:%M") if item.validated_at else None,
        "bank": "",
        "phone": "",
        "identity": "",
        "account": "",
    } for item in invoice.payments]
    return {
        "number": invoice.number,
        "issue_date": invoice.issued_at.strftime("%Y-%m-%d %H:%M"),
        "time": invoice.issued_at.strftime("%H-%M"),
        "customer": invoice.customer,
        "customer_phone": invoice.customer_phone,
        "seller": invoice.creator.full_name if invoice.creator else "",
        "payment_due_date": invoice.payment_due_date.isoformat() if invoice.payment_due_date else None,
        "subtotal": invoice.subtotal,
        "discount": invoice.discount,
        "total": invoice.total,
        "paid_total": paid_total,
        "balance": balance,
        "payment_status": payment_status,
        "call_pending": invoice.call_pending,
        "called_at": invoice.called_at.strftime("%Y-%m-%d %H:%M") if invoice.called_at else None,
        "total_bs": invoice.total_bs,
        "rate": invoice.rate,
        "status": "Anulada" if invoice.status == "ANULADA" else "Emitida",
        "reason": invoice.void_reason,
        "voided_at": invoice.voided_at.strftime("%Y-%m-%d %H:%M") if invoice.voided_at else None,
        "items": [{
            "code": item.product_code,
            "name": item.product_name,
            "quantity": item.quantity,
            "unit_price": item.unit_price,
            "line_total": item.line_total,
        } for item in invoice.items],
        "payments": payments,
        "payment_reversals": [{
            "payment_id": item.payment_id,
            "method": item.method,
            "amount": item.amount,
            "currency": "Bs." if item.currency == "VES" else "USD",
            "equivalent_usd": item.equivalent_usd,
            "reference": item.reference,
            "reason": item.reason,
            "reversed_at": item.reversed_at.strftime("%Y-%m-%d %H:%M"),
            "created_by": item.created_by,
            "refund": {
                "refunded_at": item.refund.refunded_at.strftime("%Y-%m-%d %H:%M"),
                "reference": item.refund.reference,
                "created_by": item.refund.creator.full_name if item.refund.creator else "",
            } if item.refund else None,
        } for item in invoice.payment_reversals],
        "method": ", ".join(sorted({item["method"] for item in payments})),
    }


def _validated_total(invoice):
    return money(sum(
        (item.equivalent_usd for item in invoice.payments if item.validation_status == "VALIDADO"),
        start=Decimal("0"),
    ))


def add_invoice_payment(number, payload, actor_id):
    try:
        invoice = db.session.execute(
            db.select(Invoice).where(Invoice.number == number).with_for_update()
        ).scalar_one_or_none()
        if invoice is None:
            raise LookupError("No se encontró el comprobante.")
        if invoice.status != "EMITIDA":
            raise ValueError("No se pueden registrar abonos en un comprobante anulado.")
        rate = invoice.rate
        due = money(invoice.total - _validated_total(invoice))
        payments = _validate_payments({"payments": [payload]}, due, rate)
        if not payments:
            raise ValueError("El abono debe ser mayor que cero.")
        payment = payments[0]
        customer_name = str(payload.get("customer") or invoice.customer).strip()[:150]
        if not invoice.customer_phone and payload.get("customer_phone"):
            invoice.customer_phone = str(payload["customer_phone"]).strip()[:50]
        if payment["method"] == "Pago Móvil":
            if not invoice.customer_phone or customer_name.lower() == "consumidor final":
                raise ValueError("Para agregar Pago Móvil, indica el nombre y teléfono del comprador.")
            invoice.customer = customer_name
        if payment["validation_status"] == "VALIDADO":
            payment["validated_by"] = actor_id
        entry = InvoicePayment(invoice_number=number, created_by=actor_id, **payment)
        db.session.add(entry)
        record_event(
            "facturacion",
            "abono_registrado",
            f"{number} · {payment['method']} · USD {payment['equivalent_usd']}",
            actor=actor_id,
        )
        db.session.commit()
        return entry, serialize_invoice(invoice)
    except Exception:
        db.session.rollback()
        raise


def validate_invoice_payment(payment_id, accepted, actor_id):
    try:
        payment = db.session.execute(
            db.select(InvoicePayment).where(InvoicePayment.id == payment_id).with_for_update()
        ).scalar_one_or_none()
        if payment is None:
            raise LookupError("No se encontró el pago.")
        if payment.method != "Pago Móvil":
            raise ValueError("Solo se pueden validar pagos realizados por Pago Móvil.")
        if payment.validation_status != "POR_VALIDAR":
            raise ValueError("El pago ya fue revisado.")
        invoice = db.session.execute(
            db.select(Invoice).where(Invoice.number == payment.invoice_number).with_for_update()
        ).scalar_one_or_none()
        if invoice is None:
            raise LookupError("No se encontró el comprobante del pago.")
        if invoice.status != "EMITIDA":
            raise ValueError("No se pueden validar pagos de un comprobante anulado.")
        if accepted and _validated_total(invoice) + payment.equivalent_usd > invoice.total:
            raise ValueError("Validar este pago excedería el total del comprobante.")
        payment.validation_status = "VALIDADO" if accepted else "RECHAZADO"
        payment.validated_by = actor_id
        payment.validated_at = utc_now()
        if accepted:
            invoice.call_pending = True
            invoice.called_at = None
            invoice.called_by = None
        record_event(
            "facturacion",
            "pago_movil_validado" if accepted else "pago_movil_rechazado",
            f"{invoice.number} · pago {payment.id}",
            actor=actor_id,
        )
        db.session.commit()
        return serialize_invoice(invoice)
    except Exception:
        db.session.rollback()
        raise


def mark_invoice_called(number, actor_id):
    try:
        invoice = db.session.execute(
            db.select(Invoice).where(Invoice.number == number).with_for_update()
        ).scalar_one_or_none()
        if invoice is None:
            raise LookupError("No se encontró el comprobante.")
        if not invoice.call_pending:
            raise ValueError("Este comprobante no está pendiente de llamada.")
        invoice.call_pending = False
        invoice.called_at = utc_now()
        invoice.called_by = actor_id
        record_event("facturacion", "cliente_llamado", number, actor=actor_id)
        db.session.commit()
        return serialize_invoice(invoice)
    except Exception:
        db.session.rollback()
        raise


def list_payment_follow_up():
    pending_payments = db.session.scalars(
        db.select(InvoicePayment)
        .join(Invoice, Invoice.number == InvoicePayment.invoice_number)
        .where(
            InvoicePayment.method == "Pago Móvil",
            InvoicePayment.validation_status == "POR_VALIDAR",
            Invoice.status == "EMITIDA",
        )
        .order_by(InvoicePayment.paid_at.asc(), InvoicePayment.id.asc())
    ).all()
    call_invoices = db.session.scalars(
        db.select(Invoice)
        .where(Invoice.call_pending.is_(True), Invoice.status == "EMITIDA")
        .order_by(Invoice.issued_at.asc())
    ).all()
    open_invoices = db.session.scalars(
        db.select(Invoice)
        .where(Invoice.status == "EMITIDA")
        .order_by(Invoice.issued_at.desc())
    ).all()
    return {
        "payments": [{
            "id": item.id,
            "invoice_number": item.invoice_number,
            "customer": item.invoice.customer,
            "phone": item.invoice.customer_phone,
            "amount": item.amount,
            "currency": item.currency,
            "equivalent_usd": item.equivalent_usd,
            "reference": item.reference,
            "paid_at": item.paid_at,
        } for item in pending_payments],
        "calls": [{
            "number": invoice.number,
            "customer": invoice.customer,
            "phone": invoice.customer_phone,
            "paid_total": _validated_total(invoice),
            "balance": money(invoice.total - _validated_total(invoice)),
        } for invoice in call_invoices],
        "open_invoices": [{
            "number": invoice.number,
            "customer": invoice.customer,
            "phone": invoice.customer_phone,
            "total": invoice.total,
            "paid_total": _validated_total(invoice),
            "balance": max(Decimal("0"), money(invoice.total - _validated_total(invoice))),
            "payment_due_date": invoice.payment_due_date,
        } for invoice in open_invoices if _validated_total(invoice) < invoice.total],
    }


def get_invoice(number):
    invoice = db.session.get(Invoice, number)
    return serialize_invoice(invoice) if invoice else None


def list_invoices(start=None, end=None, *, include_voided=True, limit=None):
    query = db.select(Invoice)
    if start:
        query = query.where(Invoice.issued_at >= start)
    if end:
        query = query.where(Invoice.issued_at < end)
    if not include_voided:
        query = query.where(Invoice.status == "EMITIDA")
    query = query.order_by(Invoice.issued_at.desc(), Invoice.number.desc())
    if limit:
        query = query.limit(limit)
    return [serialize_invoice(invoice) for invoice in db.session.scalars(query).all()]


def void_invoice(number, reason, actor_id):
    clean_reason = str(reason or "").strip()[:300]
    if not clean_reason:
        raise ValueError("Indica el motivo obligatorio de la anulación.")
    try:
        invoice = db.session.execute(
            db.select(Invoice).where(Invoice.number == number).with_for_update()
        ).scalar_one_or_none()
        if invoice is None:
            raise LookupError("No se encontró el comprobante.")
        if invoice.status == "ANULADA":
            raise ValueError("El comprobante ya fue anulado.")
        for item in sorted(invoice.items, key=lambda row: row.product_code):
            product = db.session.execute(
                db.select(Product).where(Product.code == item.product_code).with_for_update()
            ).scalar_one_or_none()
            if product is None:
                raise ValueError(f"No se encontró el producto {item.product_code} para restituir stock.")
            previous_base = product_stock_base_units(product)
            set_product_stock_base_units(
                product,
                previous_base + int(item.quantity),
            )
            db.session.add(InventoryMovement(
                product_code=product.code,
                kind="ANULACION",
                quantity=item.quantity,
                presentation_id=item.presentation_id,
                presentation_quantity=item.presentation_quantity,
                base_unit_delta=int(item.quantity),
                exchange_rate_snapshot=invoice.rate,
                unit_cost=item.unit_cost,
                reference=invoice.number,
                note=f"Anulación: {clean_reason}",
                occurred_at=utc_now(),
                user_id=actor_id,
            ))
        reversed_at = utc_now()
        reversed_total = Decimal("0")
        reversed_count = 0
        for payment in invoice.payments:
            if payment.validation_status == "POR_VALIDAR":
                payment.validation_status = "RECHAZADO"
                payment.validated_by = actor_id
                payment.validated_at = reversed_at
            elif payment.validation_status == "VALIDADO":
                db.session.add(InvoicePaymentReversal(
                    payment_id=payment.id,
                    invoice=invoice,
                    invoice_number=invoice.number,
                    method=payment.method,
                    amount=payment.amount,
                    currency=payment.currency,
                    equivalent_usd=payment.equivalent_usd,
                    rate=payment.rate,
                    reference=payment.reference,
                    reason=clean_reason,
                    reversed_at=reversed_at,
                    created_by=actor_id,
                ))
                reversed_total += payment.equivalent_usd
                reversed_count += 1
        invoice.status = "ANULADA"
        invoice.void_reason = clean_reason
        invoice.voided_at = reversed_at
        invoice.voided_by = actor_id
        record_event(
            "facturacion",
            "comprobante_anulado",
            f"{number} · {clean_reason} · reversos: {reversed_count} · USD {money(reversed_total)}",
            actor=actor_id,
        )
        db.session.commit()
        return serialize_invoice(invoice)
    except Exception:
        db.session.rollback()
        raise


def record_invoice_payment_refund(reversal_id, payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del reembolso no son válidos.")
    reference = str(payload.get("reference") or "").strip()[:80]
    raw_refunded_at = str(payload.get("refunded_at") or "").strip()
    if not reference:
        raise ValueError("Indica la referencia del reembolso realizado.")
    try:
        refunded_at = datetime.fromisoformat(raw_refunded_at)
    except ValueError:
        raise ValueError("Indica una fecha y hora válidas para el reembolso.") from None
    if refunded_at.tzinfo is None:
        refunded_at = refunded_at.replace(tzinfo=ZoneInfo(current_app.config["TIMEZONE"]))
    refunded_at = refunded_at.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
    if refunded_at > utc_now():
        raise ValueError("La fecha del reembolso no puede estar en el futuro.")

    try:
        reversal = db.session.execute(
            db.select(InvoicePaymentReversal)
            .where(InvoicePaymentReversal.id == reversal_id)
            .with_for_update()
        ).scalar_one_or_none()
        if reversal is None:
            raise LookupError("No se encontró el reverso.")
        if reversal.refund is not None:
            raise ValueError("Este reembolso ya fue registrado.")
        if reversal.invoice.status != "ANULADA":
            raise ValueError("Solo se pueden registrar reembolsos de comprobantes anulados.")
        refund = InvoicePaymentRefund(
            reversal=reversal,
            refunded_at=refunded_at,
            reference=reference,
            created_by=actor_id,
        )
        db.session.add(refund)
        record_event(
            "caja",
            "reembolso_manual_registrado",
            (
                f"{reversal.invoice_number} · reverso {reversal.id} · "
                f"{reversal.method} · {reversal.amount} {reversal.currency} · "
                f"referencia {reference}"
            ),
            actor=actor_id,
        )
        db.session.commit()
        return {
            "id": refund.id,
            "reversal_id": reversal.id,
            "invoice_number": reversal.invoice_number,
            "refunded_at": refund.refunded_at,
            "reference": refund.reference,
        }
    except Exception:
        db.session.rollback()
        raise
