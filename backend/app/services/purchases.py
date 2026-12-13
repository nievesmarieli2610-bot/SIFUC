from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app.models import (
    ExchangeRate,
    InventoryMovement,
    Product,
    ProductPresentation,
    Purchase,
    PurchaseItem,
    db,
)
from app.services.audit import record_event
from app.services.common import (
    FOUR_PLACES,
    money,
    product_stock_base_units,
    quantity,
    set_product_stock_base_units,
    utc_now,
)
from app.services.sales import next_document
from app.services.bcv_service import current_rate
from app.services.validators import decimal_14_4, strict_integer


def create_purchase(payload, actor_id):
    supplier = str(payload.get("supplier") or "").strip()[:150]
    if not supplier:
        raise ValueError("El proveedor es obligatorio.")
    raw_items = payload.get("items")
    if raw_items is None and payload.get("code"):
        raw_items = [{
            "code": payload.get("code"),
            "quantity": payload.get("quantity"),
            "unit_cost": payload.get("unit_cost"),
        }]
    if not isinstance(raw_items, list) or not raw_items or len(raw_items) > 60:
        raise ValueError("Agrega entre uno y 60 productos a la compra.")
    items_by_key = {}
    costs_by_code = {}
    for raw in raw_items:
        if not isinstance(raw, dict):
            raise ValueError("Hay un ítem de compra con formato inválido.")
        code = str(raw.get("code") or "").strip()
        if not code:
            raise ValueError("Selecciona todos los productos de la compra.")
        presentation_quantity = strict_integer(raw.get("quantity"), "Cantidad", minimum=1)
        unit_cost = decimal_14_4(raw.get("unit_cost"), "Costo unitario", minimum=Decimal("0"))
        presentation_id = raw.get("presentation_id")
        if presentation_id is not None:
            presentation_id = strict_integer(presentation_id, "Presentación", minimum=1)
            presentation = db.session.get(ProductPresentation, presentation_id)
            if presentation is None or presentation.product_code != code:
                raise ValueError("La presentación no pertenece al producto seleccionado.")
            if not presentation.is_active:
                raise ValueError("La presentación seleccionada no está activa.")
            base_quantity = presentation_quantity * presentation.conversion_factor
        else:
            presentation_id = None
            base_quantity = presentation_quantity
        previous_cost = costs_by_code.get(code)
        if previous_cost is not None and previous_cost != unit_cost:
            raise ValueError(f"Elimina las líneas contradictorias de {code} o usa un solo costo unitario.")
        costs_by_code[code] = unit_cost

        key = (code, presentation_id)
        previous = items_by_key.get(key)
        if previous:
            previous["quantity"] += base_quantity
            previous["presentation_quantity"] += presentation_quantity
        else:
            items_by_key[key] = {
                "code": code,
                "quantity": base_quantity,
                "presentation_quantity": presentation_quantity,
                "presentation_id": presentation_id,
                "unit_cost": unit_cost,
            }

    rate = current_rate()
    if rate is None or rate <= 0:
        raise ValueError("No hay una tasa BCV válida. Registra la tasa de hoy antes de comprar.")
    method = str(payload.get("method") or "Efectivo USD").strip()
    if method not in {"Efectivo USD", "Efectivo Bs", "Pago Móvil", "Transferencia", "Punto de Venta"}:
        raise ValueError("Selecciona un método de pago válido.")

    try:
        products = {}
        for code in sorted({item["code"] for item in items_by_key.values()}):
            product = db.session.execute(
                db.select(Product).where(Product.code == code, Product.active.is_(True)).with_for_update()
            ).scalar_one_or_none()
            if product is None:
                raise ValueError(f"El producto {code} no está disponible.")
            products[code] = product
        purchase_number = next_document(db.session, "compras", "C")
        purchase = Purchase(
            number=purchase_number,
            date=utc_now(),
            supplier=supplier,
            total=Decimal("0"),
            total_bs=Decimal("0"),
            rate=rate,
            payment_method=method,
            created_by=actor_id,
        )
        db.session.add(purchase)
        db.session.flush()
        total = Decimal("0")
        item_count = Decimal("0")
        for item in items_by_key.values():
            code = item["code"]
            product = products[code]
            old_stock = Decimal(product_stock_base_units(product))
            new_stock = old_stock + item["quantity"]
            if new_stock <= 0:
                raise ValueError("La existencia resultante debe ser mayor que cero.")
            new_cost = (
                (old_stock * product.cost + item["quantity"] * item["unit_cost"]) / new_stock
            ).quantize(FOUR_PLACES, rounding=ROUND_HALF_UP)
            line_total = money(item["quantity"] * item["unit_cost"])
            set_product_stock_base_units(product, int(new_stock))
            product.cost = new_cost
            db.session.add(PurchaseItem(
                purchase_number=purchase_number,
                product_code=code,
                product_name=product.name,
                quantity=item["quantity"],
                unit_cost=item["unit_cost"],
                subtotal=line_total,
                presentation_id=item["presentation_id"],
                presentation_quantity=item["presentation_quantity"],
                base_unit_delta=item["quantity"],
                exchange_rate_snapshot=rate,
            ))
            db.session.add(InventoryMovement(
                product_code=code,
                kind="COMPRA",
                quantity=Decimal(item["quantity"]),
                presentation_id=item["presentation_id"],
                presentation_quantity=item["presentation_quantity"],
                base_unit_delta=item["quantity"],
                exchange_rate_snapshot=rate,
                unit_cost=item["unit_cost"],
                reference=purchase_number,
                note=f"Compra · {supplier}",
                occurred_at=purchase.date,
                user_id=actor_id,
            ))
            total += line_total
            item_count += item["quantity"]
        purchase.total = money(total)
        purchase.total_bs = money(purchase.total * rate)
        record_event("compras", "compra_registrada", f"{purchase_number} · {supplier} · USD {purchase.total}", actor=actor_id)
        db.session.commit()
        return {
            "number": purchase.number,
            "date": purchase.date.strftime("%Y-%m-%d %H:%M"),
            "supplier": purchase.supplier,
            "count": item_count,
            "total": purchase.total,
            "total_bs": purchase.total_bs,
            "rate": purchase.rate,
        }
    except Exception:
        db.session.rollback()
        raise


def list_purchases(start=None, end=None):
    query = db.select(Purchase).order_by(Purchase.date.desc())
    if start:
        query = query.where(Purchase.date >= start)
    if end:
        query = query.where(Purchase.date < end)
    return [{
        "number": row.number,
        "date": row.date.strftime("%Y-%m-%d"),
        "supplier": row.supplier,
        "count": sum((item.quantity for item in row.items), Decimal("0")),
        "total": row.total,
        "total_bs": row.total_bs,
        "rate": row.rate,
        "items": row.items,
    } for row in db.session.scalars(query).all()]
