from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import os
from zoneinfo import ZoneInfo

CENT = Decimal("0.01")
FOUR_PLACES = Decimal("0.0001")


def decimal_value(value, field, *, minimum=None, maximum=None):
    try:
        result = Decimal(str(value).strip())
    except (InvalidOperation, AttributeError, TypeError, ValueError):
        raise ValueError(f"{field} debe ser un número válido.") from None
    if not result.is_finite():
        raise ValueError(f"{field} debe ser un número finito.")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field} no puede ser menor que {minimum}.")
    if maximum is not None and result > maximum:
        raise ValueError(f"{field} no puede ser mayor que {maximum}.")
    return result


def money(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def quantity(value, field="Cantidad"):
    return decimal_value(value, field, minimum=Decimal("0.0001")).quantize(
        FOUR_PLACES, rounding=ROUND_HALF_UP
    )


def product_stock_base_units(product):
    stock = Decimal(str(product.stock))
    if product.stock_base_units is None:
        if stock != stock.to_integral_value():
            raise ValueError(
                f"El stock de {product.code} no puede convertirse a unidades base "
                "sin perder decimales; reconcilia el inventario antes de modificarlo."
            )
        return int(stock)
    base_units = int(product.stock_base_units)
    if stock != Decimal(base_units):
        raise ValueError(
            f"El stock de {product.code} no coincide con stock_base_units; "
            "reconcilia el inventario antes de modificarlo."
        )
    return base_units


def set_product_stock_base_units(product, base_units):
    if isinstance(base_units, bool) or not isinstance(base_units, int) or base_units < 0:
        raise ValueError("El stock en unidades base debe ser un entero no negativo.")
    product.stock = Decimal(base_units)
    product.stock_base_units = base_units


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def business_today():
    return business_now().date()


def business_now():
    return datetime.now(ZoneInfo(os.environ.get("TIMEZONE", "America/Caracas")))


def business_midnight_utc(day: date):
    zone = ZoneInfo(os.environ.get("TIMEZONE", "America/Caracas"))
    local_midnight = datetime.combine(day, time.min, tzinfo=zone)
    return local_midnight.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)
