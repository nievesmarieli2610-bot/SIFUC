from datetime import date
from decimal import Decimal

from app.models import Expense, InventoryMovement, Product, User, db
from app.services.audit import record_event
from app.services.common import (
    money,
    product_stock_base_units,
    quantity,
    set_product_stock_base_units,
    utc_now,
)
from app.services.bcv_service import current_rate
from app.services.validators import decimal_12_2, strict_integer, validate_name

PAYMENT_METHODS = {"Efectivo USD", "Efectivo Bs", "Pago Móvil", "Transferencia", "Punto de Venta"}


def create_expense(payload, actor_id):
    concept = validate_name(payload.get("concept") or "", "Concepto", max_length=150)
    category = validate_name(payload.get("category") or "Operativo", "Categoría", max_length=60)
    if not concept:
        raise ValueError("El concepto del gasto es obligatorio.")
    amount = decimal_12_2(payload.get("amount", "0"), "Monto", minimum=Decimal("0.01"))
    if amount <= 0:
        raise ValueError("El monto del gasto debe ser mayor que cero.")
    method = str(payload.get("method") or "").strip()
    if method not in PAYMENT_METHODS:
        raise ValueError("Selecciona un método de pago válido.")
    rate = current_rate()
    if rate is None or rate <= 0:
        raise ValueError("No hay una tasa BCV válida para registrar el gasto.")
    expense = Expense(
        date=utc_now(),
        concept=concept,
        category=category,
        amount=amount,
        method=method,
        rate=rate,
        created_by=actor_id,
    )
    try:
        db.session.add(expense)
        record_event("egresos", "gasto_registrado", f"{concept} · USD {amount} · {method}", actor=actor_id)
        db.session.commit()
        return expense
    except Exception:
        db.session.rollback()
        raise


def create_shrinkage(payload, actor_id):
    code = str(payload.get("code") or "").strip()
    amount = strict_integer(payload.get("quantity"), "Cantidad", minimum=1)
    reason = str(payload.get("reason") or "").strip()[:300]
    if not reason:
        raise ValueError("El motivo de la merma es obligatorio.")
    try:
        product = db.session.execute(
            db.select(Product).where(Product.code == code, Product.active.is_(True)).with_for_update()
        ).scalar_one_or_none()
        if product is None:
            raise LookupError("El producto no está disponible.")
        available = product_stock_base_units(product)
        if available < amount:
            raise ValueError(f"Stock insuficiente: hay {product.stock} {product.unit}.")
        set_product_stock_base_units(product, available - amount)
        db.session.add(InventoryMovement(
            product_code=code,
            kind="MERMA",
            quantity=Decimal(-amount),
            base_unit_delta=-amount,
            unit_cost=product.cost,
            reference=f"ME-{utc_now():%Y%m%d%H%M%S}",
            note=reason,
            occurred_at=utc_now(),
            user_id=actor_id,
        ))
        record_event("egresos", "merma_registrada", f"{code} · {amount} · {reason}", actor=actor_id)
        db.session.commit()
        return {
            "product": {
                "code": product.code,
                "name": product.name,
                "stock": product.stock,
                "unit": product.unit,
            },
            "quantity": amount,
            "reason": reason,
            "date": utc_now().strftime("%Y-%m-%d"),
        }
    except Exception:
        db.session.rollback()
        raise


def list_expenses(start=None, end=None):
    query = db.select(Expense).order_by(Expense.date.desc())
    if start:
        query = query.where(Expense.date >= start)
    if end:
        query = query.where(Expense.date < end)
    return [{
        "date": row.date.strftime("%Y-%m-%d"),
        "concept": row.concept,
        "category": row.category,
        "method": row.method,
        "amount": row.amount,
    } for row in db.session.scalars(query).all()]


def list_shrinkages(start=None, end=None):
    query = (
        db.select(InventoryMovement)
        .join(Product)
        .outerjoin(User, InventoryMovement.user_id == User.id)
        .where(InventoryMovement.kind == "MERMA")
        .order_by(InventoryMovement.occurred_at.desc(), InventoryMovement.id.desc())
    )
    if start:
        query = query.where(InventoryMovement.occurred_at >= start)
    if end:
        query = query.where(InventoryMovement.occurred_at < end)
    return [{
        "id": row.id,
        "date": row.occurred_at.strftime("%Y-%m-%d"),
        "product": row.product.name,
        "product_code": row.product_code,
        "quantity": abs(row.quantity),
        "reason": row.note,
        "user": row.user.full_name if row.user else "—",
    } for row in db.session.scalars(query).all()]
