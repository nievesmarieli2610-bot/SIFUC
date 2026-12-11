from decimal import Decimal

import pytest

from app.services.validators import (
    bolivar_price,
    decimal_12_2,
    formula_price,
    normalize_barcode,
    normalize_supplier_code,
    strict_integer,
    validate_name,
)


@pytest.mark.parametrize("value", ["Papel Bond Á4 - Resma", "Resma 500", "Ñandú."])
def test_validate_name_accepts_spanish_letters_numbers_and_basic_separators(value):
    assert validate_name(value) == value


def test_validate_name_normalizes_decomposed_accents():
    assert validate_name("Cafe\u0301") == "Café"


@pytest.mark.parametrize("value", ["Papel @ Bond", "A/B", "Producto+IVA", ""])
def test_validate_name_rejects_symbols_and_empty_values(value):
    with pytest.raises(ValueError):
        validate_name(value)


def test_supplier_codes_normalize_case_and_trim():
    assert normalize_supplier_code("  ab-12/a_b.  ") == "AB-12/A_B."


@pytest.mark.parametrize("value", ["CODE WITH SPACE", "BAD@CODE", ""])
def test_supplier_codes_reject_spaces_and_unsupported_symbols(value):
    with pytest.raises(ValueError):
        normalize_supplier_code(value)


def test_barcode_is_optional_but_ascii_alphanumeric_when_provided():
    assert normalize_barcode(None) is None
    assert normalize_barcode("  0123456789  ") == "0123456789"
    with pytest.raises(ValueError):
        normalize_barcode("0123 456")


def test_integer_validator_rejects_decimal_values():
    assert strict_integer("2500", minimum=1) == 2500
    with pytest.raises(ValueError):
        strict_integer("2.0")
    with pytest.raises(ValueError):
        strict_integer(2.0)


def test_currency_validator_requires_exact_decimal_scale_and_never_float():
    assert decimal_12_2(Decimal("12.30")) == Decimal("12.30")
    assert decimal_12_2("9999999999.99") == Decimal("9999999999.99")
    with pytest.raises(ValueError):
        decimal_12_2(12.30)
    with pytest.raises(ValueError):
        decimal_12_2(Decimal("12.301"))
    with pytest.raises(ValueError):
        decimal_12_2("10000000000.00")


def test_formula_and_bolivar_prices_use_decimal_arithmetic():
    assert formula_price(Decimal("10.00"), Decimal("25.00")) == Decimal("12.50")
    assert bolivar_price(Decimal("12.50"), Decimal("40.0000")) == Decimal("500.00")
    with pytest.raises(ValueError):
        bolivar_price(Decimal("12.50"), 40.0)
    with pytest.raises(ValueError):
        formula_price(Decimal("9999999999.99"), Decimal("999.99"))
