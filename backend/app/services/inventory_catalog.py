from decimal import Decimal

from sqlalchemy.exc import IntegrityError

from app.models import (
    Product,
    ProductBarcode,
    ProductPresentation,
    Supplier,
    SupplierProduct,
    db,
)
from app.services.audit import record_event
from app.services.bcv_service import current_rate, is_rate_blocked_today
from app.services.common import utc_now
from app.services.validators import (
    bolivar_price,
    decimal_12_2,
    decimal_14_4,
    formula_price,
    normalize_barcode,
    normalize_supplier_code,
    strict_integer,
    validate_name,
)


def create_supplier(payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del proveedor no son válidos.")
    supplier = Supplier(
        name=validate_name(payload.get("name", ""), "Nombre del proveedor", max_length=150),
        email=(str(payload.get("email") or "").strip() or None),
        phone=(str(payload.get("phone") or "").strip() or None),
        is_active=True,
        created_at=utc_now(),
    )
    try:
        db.session.add(supplier)
        db.session.flush()
        record_event("proveedores", "proveedor_creado", supplier.name, actor=actor_id)
        db.session.commit()
        return supplier
    except Exception:
        db.session.rollback()
        raise


def link_supplier_product(supplier_id, product_code, raw_supplier_code, actor_id):
    supplier_code = normalize_supplier_code(raw_supplier_code)
    supplier = db.session.get(Supplier, supplier_id)
    product = db.session.get(Product, product_code)
    if supplier is None or not supplier.is_active:
        raise LookupError("El proveedor no está disponible.")
    if product is None or not product.active:
        raise LookupError("El producto no está disponible.")
    link = SupplierProduct(
        supplier_id=supplier.id,
        product_code=product.code,
        supplier_code=supplier_code,
    )
    try:
        db.session.add(link)
        record_event(
            "proveedores",
            "producto_proveedor_vinculado",
            f"{supplier.name} · {product.code} · {supplier_code}",
            actor=actor_id,
        )
        db.session.commit()
        return link
    except IntegrityError as error:
        db.session.rollback()
        raise ValueError("El proveedor ya usa ese código para otro producto o el vínculo ya existe.") from error
    except Exception:
        db.session.rollback()
        raise


def create_product_presentation(product_code, payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos de la presentación no son válidos.")
    if is_rate_blocked_today():
        raise ValueError(
            "La tasa BCV está bloqueada por una caída; las conversiones de presentación "
            "se reanudan cuando se autorice una tasa operativa."
        )
    product = db.session.get(Product, product_code)
    if product is None or not product.active:
        raise LookupError("El producto no está disponible.")

    name = validate_name(payload.get("name", ""), "Nombre de la presentación", max_length=80)
    factor = strict_integer(payload.get("conversion_factor"), "Factor de conversión", minimum=1)
    cost = decimal_14_4(payload.get("cost_usd"), "Costo USD", minimum=Decimal("0"))
    mode = str(payload.get("pricing_mode") or "").strip()
    if mode == "manual":
        margin = None
        price = decimal_12_2(payload.get("price_usd"), "Precio USD", minimum=Decimal("0"))
    elif mode == "formula":
        margin = decimal_12_2(
            payload.get("margin_percent"),
            "Margen",
            minimum=Decimal("0"),
            maximum=Decimal("999.99"),
        )
        price = formula_price(cost, margin)
    else:
        raise ValueError("El modo de precio debe ser manual o formula.")

    rate = current_rate()
    if mode == "formula" and rate is None:
        raise ValueError("No hay una tasa BCV operativa para calcular el precio automático.")
    price_ves = bolivar_price(price, rate) if rate is not None else None
    presentation = ProductPresentation(
        product_code=product.code,
        name=name,
        conversion_factor=factor,
        cost_usd=cost,
        pricing_mode=mode,
        margin_percent=margin,
        price_usd=price,
        price_ves_snapshot=price_ves,
        is_active=True,
    )
    try:
        db.session.add(presentation)
        db.session.flush()
        record_event(
            "productos",
            "presentacion_creada",
            f"{product.code} · {name} · factor {factor} · USD {price}",
            actor=actor_id,
        )
        db.session.commit()
        return presentation
    except IntegrityError as error:
        db.session.rollback()
        raise ValueError("Ya existe una presentación con ese nombre o factor para el producto.") from error
    except Exception:
        db.session.rollback()
        raise


def assign_product_barcode(product_code, raw_barcode, actor_id, *, presentation_id=None):
    barcode = normalize_barcode(raw_barcode)
    if barcode is None:
        raise ValueError("Indica un código de barras.")
    product = db.session.get(Product, product_code)
    if product is None or not product.active:
        raise LookupError("El producto no está disponible.")
    if presentation_id is not None:
        presentation_id = strict_integer(presentation_id, "Identificador de presentación", minimum=1)
        presentation = db.session.get(ProductPresentation, presentation_id)
        if presentation is None or presentation.product_code != product.code or not presentation.is_active:
            raise ValueError("La presentación no pertenece al producto o no está activa.")

    legacy_owner = db.session.scalar(
        db.select(Product.code).where(Product.barcode == barcode).limit(1)
    )
    if legacy_owner or db.session.scalar(
        db.select(ProductBarcode.id).where(ProductBarcode.barcode == barcode).limit(1)
    ):
        raise ValueError("El código de barras ya está asignado a otro registro.")

    barcode_row = ProductBarcode(
        barcode=barcode,
        product_code=product.code,
        presentation_id=presentation_id,
        created_at=utc_now(),
    )
    try:
        db.session.add(barcode_row)
        record_event("productos", "codigo_barras_asignado", f"{product.code} · {barcode}", actor=actor_id)
        db.session.commit()
        return barcode_row
    except IntegrityError as error:
        db.session.rollback()
        raise ValueError("El código de barras ya está asignado.") from error
    except Exception:
        db.session.rollback()
        raise
