from decimal import Decimal

from sqlalchemy import or_

from app.models import InventoryMovement, Product, ProductBarcode, db
from app.services.audit import record_event
from app.services.common import (
    decimal_value,
    product_stock_base_units,
    quantity,
    set_product_stock_base_units,
    utc_now,
)
from app.services.validators import decimal_12_2, decimal_14_4, normalize_barcode, strict_integer, validate_name


def product_data(product):
    return {
        "code": product.code,
        "barcode": product.barcode or "",
        "name": product.name,
        "category": product.category,
        "unit": product.unit,
        "stock": product.stock,
        "minimum": product.minimum,
        "cost": product.cost,
        "price": product.price,
        "active": product.active,
    }


def list_products(*, include_archived=False, search=""):
    query = db.select(Product)
    if not include_archived:
        query = query.where(Product.active.is_(True))
    if search:
        term = f"%{search.strip()}%"
        query = query.where(or_(
            Product.code.ilike(term),
            Product.name.ilike(term),
            Product.category.ilike(term),
            Product.barcode.ilike(term),
        ))
    return [product_data(row) for row in db.session.scalars(query.order_by(Product.name)).all()]


def save_product(payload, actor_id, *, code=None):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del producto no son válidos.")
    clean_code = str(payload.get("code", code or "")).strip()
    name = validate_name(payload.get("name", ""), "Nombre del producto", max_length=120)
    if not clean_code or len(clean_code) > 40:
        raise ValueError("El código es obligatorio y no debe exceder 40 caracteres.")
    category = validate_name(payload.get("category") or "General", "Categoría", max_length=60)
    unit = validate_name(payload.get("unit") or "unidad", "Unidad", max_length=20)
    barcode = normalize_barcode(payload.get("barcode"), max_length=60)
    cost = decimal_14_4(payload.get("cost", "0"), "Costo", minimum=Decimal("0"))
    price = decimal_12_2(payload.get("price", "0"), "Precio", minimum=Decimal("0"))
    minimum = strict_integer(payload.get("minimum", 0), "Stock mínimo", minimum=0)
    desired_stock = strict_integer(payload.get("stock", 0), "Existencia", minimum=0)
    reason = str(payload.get("reason") or "").strip()[:300]

    try:
        product = db.session.execute(
            db.select(Product).where(Product.code == clean_code).with_for_update()
        ).scalar_one_or_none()
        if code and code != clean_code:
            raise ValueError("No se permite cambiar el código de un producto; archívalo y crea otro.")
        is_new = product is None
        if not is_new and not product.active:
            raise ValueError("El producto está archivado.")
        if barcode:
            legacy_owner = db.session.scalar(
                db.select(Product.code).where(
                    Product.barcode == barcode,
                    Product.code != clean_code,
                ).limit(1)
            )
            presentation_owner = db.session.scalar(
                db.select(ProductBarcode.product_code).where(
                    ProductBarcode.barcode == barcode,
                    ProductBarcode.product_code != clean_code,
                ).limit(1)
            )
            if legacy_owner or presentation_owner:
                raise ValueError("El código de barras ya está asignado a otro producto.")
        if is_new:
            product = Product(
                code=clean_code,
                name=name,
                category=category or "General",
                unit=unit or "unidad",
                stock=Decimal("0"),
                stock_base_units=0,
                minimum=Decimal(minimum),
                minimum_base_units=max(1, minimum),
                cost=cost,
                price=price,
                barcode=barcode,
            )
            db.session.add(product)
            db.session.flush()
        else:
            old_cost = product.cost
            old_price = product.price
            product.name = name
            product.category = category or "General"
            product.unit = unit or "unidad"
            product.minimum = Decimal(minimum)
            product.minimum_base_units = max(1, minimum)
            product.cost = cost
            product.price = price
            product.barcode = barcode
            if old_cost != cost:
                record_event("productos", "costo_cambiado", f"{product.code}: {old_cost} -> {cost}", actor=actor_id)
            if old_price != price:
                record_event("productos", "precio_cambiado", f"{product.code}: {old_price} -> {price}", actor=actor_id)

        previous_base = product_stock_base_units(product)
        difference = desired_stock - previous_base
        if difference:
            if not reason:
                raise ValueError("Indica el motivo del ajuste de existencia.")
            set_product_stock_base_units(product, desired_stock)
            db.session.add(InventoryMovement(
                product_code=product.code,
                kind="APERTURA" if is_new else "AJUSTE",
                quantity=Decimal(desired_stock - previous_base),
                base_unit_delta=desired_stock - previous_base,
                unit_cost=product.cost,
                reference=f"PR-{product.code}",
                note=reason,
                occurred_at=utc_now(),
                user_id=actor_id,
            ))
        record_event("productos", "producto_creado" if is_new else "producto_editado", product.code, actor=actor_id)
        db.session.commit()
        return product_data(product)
    except Exception:
        db.session.rollback()
        raise


def archive_product(code, actor_id):
    product = db.session.execute(
        db.select(Product).where(Product.code == code).with_for_update()
    ).scalar_one_or_none()
    if product is None:
        raise LookupError("No se encontró el producto.")
    if not product.active:
        raise ValueError("El producto ya está archivado.")
    if product_stock_base_units(product) > 0:
        raise ValueError("Lleva la existencia a cero mediante ajuste o merma antes de archivar el producto.")
    product.active = False
    record_event("productos", "producto_archivado", product.code, actor=actor_id)
    db.session.commit()


def adjust_stock(payload, actor_id):
    code = str(payload.get("code", "")).strip()
    kind = str(payload.get("kind", "")).strip().upper()
    amount = strict_integer(payload.get("quantity"), "Cantidad", minimum=1)
    reason = str(payload.get("reason") or "").strip()[:300]
    if not code or kind not in {"MERMA", "AJUSTE"}:
        raise ValueError("Selecciona un producto y tipo de movimiento válido.")
    direction = str(payload.get("direction") or "").strip().lower()
    if kind == "AJUSTE" and direction not in {"entrada", "salida"}:
        raise ValueError("Para un ajuste indica explícitamente direction como entrada o salida.")
    if not reason:
        raise ValueError("El motivo del movimiento es obligatorio.")
    signed_amount = -amount if kind == "MERMA" or direction == "salida" else amount
    try:
        product = db.session.execute(
            db.select(Product).where(Product.code == code, Product.active.is_(True)).with_for_update()
        ).scalar_one_or_none()
        if product is None:
            raise LookupError("El producto no está disponible.")
        previous_base = product_stock_base_units(product)
        new_stock = previous_base + signed_amount
        if new_stock < 0:
            raise ValueError(f"Existencia insuficiente: hay {product.stock} {product.unit}.")
        set_product_stock_base_units(product, new_stock)
        movement = InventoryMovement(
            product_code=code,
            kind=kind,
            quantity=Decimal(signed_amount),
            base_unit_delta=signed_amount,
            unit_cost=product.cost,
            reference=f"{kind[:2]}-{utc_now():%Y%m%d%H%M%S}",
            note=reason,
            occurred_at=utc_now(),
            user_id=actor_id,
        )
        db.session.add(movement)
        record_event("inventario", "merma" if kind == "MERMA" else "ajuste_stock", f"{code} {signed_amount} · {reason}", actor=actor_id)
        db.session.commit()
        return product_data(product)
    except Exception:
        db.session.rollback()
        raise


def list_inventory_movements(*, kind=None, product_code=None, search=""):
    query = db.select(InventoryMovement).join(Product).order_by(
        InventoryMovement.occurred_at,
        InventoryMovement.id,
    )
    if kind:
        query = query.where(InventoryMovement.kind == kind)
    if product_code:
        query = query.where(InventoryMovement.product_code == product_code)
    if search:
        term = f"%{search.strip()}%"
        query = query.where(or_(
            Product.name.ilike(term),
            Product.code.ilike(term),
            InventoryMovement.reference.ilike(term),
            InventoryMovement.note.ilike(term),
        ))
    rows = db.session.scalars(query).all()
    balances = {}
    enriched = []
    for row in rows:
        balances[row.product_code] = balances.get(row.product_code, Decimal("0")) + row.quantity
        product = row.product
        item = {
            "id": row.id,
            "date": row.occurred_at,
            "type": row.kind,
            "product": product.name,
            "product_code": product.code,
            "reference": row.reference,
            "quantity": row.quantity,
            "balance": balances[row.product_code],
            "note": row.note,
        }
        term = search.strip().lower()
        if not term or term in f"{product.name} {product.code} {row.reference} {row.note}".lower():
            enriched.append(item)
    return list(reversed(enriched))
