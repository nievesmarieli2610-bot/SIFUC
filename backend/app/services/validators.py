import re
import unicodedata
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


_SUPPLIER_CODE_SEPARATORS = frozenset("-_/.")
_BARCODE_PATTERN = re.compile(r"^[A-Za-z0-9]+$")
_INTEGER_PATTERN = re.compile(r"^[0-9]+$")
_VENEZUELAN_MOBILE_PATTERN = re.compile(r"^04(?:12|14|16|24|26)[0-9]{7}$")
_BANK_CODE_PATTERN = re.compile(r"^[0-9]{4}$")


def validate_name(value, field="Nombre", *, max_length=120):
    if not isinstance(value, str):
        raise ValueError(f"{field} debe ser texto.")
    name = unicodedata.normalize("NFC", value.strip())
    if not name or len(name) > max_length:
        raise ValueError(f"{field} es obligatorio y no debe exceder {max_length} caracteres.")
    if any(
        not (unicodedata.category(char)[0] in {"L", "N"} or char in " -.")
        for char in name
    ):
        raise ValueError(f"{field} solo puede contener letras, números, espacios, guiones y puntos.")
    return name


def normalize_bank_name(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("El nombre del banco debe ser texto.")
    name = unicodedata.normalize("NFC", value.strip())
    if len(name) > 100 or any(
        unicodedata.category(char)[0] != "L" and char != " "
        for char in name
    ):
        raise ValueError("El banco solo puede contener letras y espacios.")
    return name


def normalize_bank_code(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("El código bancario debe ser texto.")
    code = value.strip()
    if code and not _BANK_CODE_PATTERN.fullmatch(code):
        raise ValueError("El código bancario debe contener exactamente cuatro dígitos.")
    return code


def normalize_venezuelan_mobile(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("El número de celular debe ser texto.")
    phone = re.sub(r"[\s-]", "", value)
    if not _VENEZUELAN_MOBILE_PATTERN.fullmatch(phone):
        raise ValueError("El celular debe usar un prefijo venezolano válido (0412, 0414, 0416, 0424 o 0426) y siete dígitos.")
    return phone


def normalize_venezuelan_identity(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("El RIF o cédula debe ser texto.")
    identity = re.sub(r"[\s-]", "", value).upper()
    match = re.fullmatch(r"([VEJG])([0-9]+)", identity)
    if not match:
        raise ValueError("El RIF o cédula debe iniciar con V-, E-, J- o G- y contener solo dígitos.")
    prefix, digits = match.groups()
    valid_length = 6 <= len(digits) <= 9 if prefix in {"V", "E"} else len(digits) == 9
    if not valid_length:
        raise ValueError("La cédula debe tener de 6 a 9 dígitos y el RIF J/G debe tener 9 dígitos.")
    return f"{prefix}-{digits}"


def normalize_supplier_code(value, *, max_length=80):
    if not isinstance(value, str):
        raise ValueError("El código del proveedor debe ser texto.")
    code = value.strip().upper()
    if not code or len(code) > max_length:
        raise ValueError(f"El código del proveedor es obligatorio y no debe exceder {max_length} caracteres.")
    if any(not (char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" or char in _SUPPLIER_CODE_SEPARATORS) for char in code):
        raise ValueError("El código del proveedor solo puede contener letras, números, -, _, / y .")
    return code


def normalize_barcode(value, *, max_length=80):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("El código de barras debe ser texto.")
    barcode = value.strip()
    if not barcode:
        return None
    if len(barcode) > max_length or not _BARCODE_PATTERN.fullmatch(barcode):
        raise ValueError("El código de barras solo puede contener caracteres alfanuméricos sin espacios.")
    return barcode


def strict_integer(value, field="Cantidad", *, minimum=None):
    if isinstance(value, bool):
        raise ValueError(f"{field} debe ser un número entero.")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and _INTEGER_PATTERN.fullmatch(value.strip()):
        result = int(value.strip())
    else:
        raise ValueError(f"{field} debe ser un número entero sin decimales.")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field} no puede ser menor que {minimum}.")
    return result


def decimal_12_2(value, field="Monto", *, minimum=None, maximum=None):
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(f"{field} debe ser Decimal o texto decimal; no se aceptan float.")
    if not isinstance(value, (Decimal, str, int)):
        raise ValueError(f"{field} debe ser Decimal o texto decimal.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} debe ser un valor decimal válido.") from None
    if not result.is_finite():
        raise ValueError(f"{field} debe ser un decimal finito.")
    quantized = result.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantized != result.normalize():
        raise ValueError(f"{field} excede la precisión de 2 decimales.")
    if quantized.copy_abs() >= Decimal("10000000000"):
        raise ValueError(f"{field} excede el máximo DECIMAL(12, 2).")
    if minimum is not None and quantized < minimum:
        raise ValueError(f"{field} no puede ser menor que {minimum}.")
    if maximum is not None and quantized > maximum:
        raise ValueError(f"{field} no puede ser mayor que {maximum}.")
    return quantized


def decimal_14_4(value, field="Monto", *, minimum=None, maximum=None):
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError(f"{field} debe ser Decimal o texto decimal; no se aceptan float.")
    if not isinstance(value, (Decimal, str, int)):
        raise ValueError(f"{field} debe ser Decimal o texto decimal.")
    try:
        result = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field} debe ser un valor decimal válido.") from None
    if not result.is_finite():
        raise ValueError(f"{field} debe ser un decimal finito.")
    quantized = result.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if quantized != result.normalize():
        raise ValueError(f"{field} excede la precisión de 4 decimales.")
    if quantized.copy_abs() >= Decimal("10000000000"):
        raise ValueError(f"{field} excede el máximo DECIMAL(14, 4).")
    if minimum is not None and quantized < minimum:
        raise ValueError(f"{field} no puede ser menor que {minimum}.")
    if maximum is not None and quantized > maximum:
        raise ValueError(f"{field} no puede ser mayor que {maximum}.")
    return quantized


def formula_price(cost_usd, margin_percent):
    cost = decimal_14_4(cost_usd, "Costo", minimum=Decimal("0"))
    margin = decimal_12_2(margin_percent, "Margen", minimum=Decimal("0"))
    calculated = cost * (Decimal("1") + margin / Decimal("100"))
    rounded = calculated.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return decimal_12_2(rounded, "Precio calculado", minimum=Decimal("0"))


def bolivar_price(price_usd, exchange_rate):
    price = decimal_12_2(price_usd, "Precio USD", minimum=Decimal("0"))
    if isinstance(exchange_rate, float):
        raise ValueError("La tasa debe ser Decimal o texto decimal; no se aceptan float.")
    rate = Decimal(str(exchange_rate))
    if not rate.is_finite() or rate <= 0:
        raise ValueError("La tasa BCV debe ser un decimal positivo.")
    calculated = price * rate
    rounded = calculated.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return decimal_12_2(rounded, "Precio equivalente en Bs.", minimum=Decimal("0"))
