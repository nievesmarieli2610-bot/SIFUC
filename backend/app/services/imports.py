from datetime import date, datetime
from decimal import Decimal
import csv
import io

from openpyxl import load_workbook
from sqlalchemy.exc import IntegrityError

from app.models import ImportBatch, ImportBatchRow, InventoryMovement, Product, db
from app.services.audit import record_event
from app.services.common import (
    product_stock_base_units,
    set_product_stock_base_units,
    utc_now,
)
from app.services.validators import (
    decimal_12_2,
    decimal_14_4,
    normalize_barcode,
    strict_integer,
    validate_name,
)


REQUIRED_COLUMNS = ("code", "name", "stock", "minimum", "cost", "price")


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        return str(value)
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _headers(ws):
    return {str(cell.value).strip().lower(): cell.column for cell in ws[1] if cell.value is not None}


def _read_csv_rows(file_storage):
    text = file_storage.read().decode("utf-8")
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for row in reader:
        rows.append({k.strip().lower() if k else k: v for k, v in row.items()})
    if not rows:
        return {}, []
    headers = {col: idx + 1 for idx, col in enumerate(rows[0].keys())}
    return headers, rows


def preview_excel(file_storage, actor_id):
    if file_storage is None:
        raise ValueError("Selecciona un archivo .xlsx o .csv.")
    filename = (file_storage.filename or "inventario.xlsx").strip()
    is_csv = filename.lower().endswith(".csv")
    is_xlsx = filename.lower().endswith(".xlsx")
    if not is_csv and not is_xlsx:
        raise ValueError("El archivo debe tener extensión .xlsx o .csv.")

    if is_csv:
        headers, rows = _read_csv_rows(file_storage)
        missing = [column for column in REQUIRED_COLUMNS if column not in headers]
        if missing:
            raise ValueError("Faltan columnas obligatorias: " + ", ".join(missing))

        batch = ImportBatch(filename=filename, status="preview", created_by=actor_id, created_at=utc_now())
        db.session.add(batch)
        db.session.flush()

        all_valid = True
        for row_number, source in enumerate(rows, start=2):
            errors = []
            parsed = {}
            try:
                code = str(source.get("code") or "").strip()
                if not code or len(code) > 40:
                    raise ValueError("Código obligatorio (máximo 40 caracteres).")
                parsed["code"] = code
                parsed["name"] = validate_name(source.get("name"), "Nombre", max_length=120)
                parsed["category"] = validate_name(source.get("category") or "General", "Categoría", max_length=60)
                parsed["unit"] = validate_name(source.get("unit") or "unidad", "Unidad", max_length=20)
                parsed["stock"] = strict_integer(source.get("stock", 0), "Stock", minimum=0)
                parsed["minimum"] = strict_integer(source.get("minimum", 0), "Stock mínimo", minimum=0)
                parsed["cost"] = decimal_14_4(source.get("cost", 0), "Costo", minimum=Decimal("0"))
                parsed["price"] = decimal_12_2(source.get("price", 0), "Precio", minimum=Decimal("0"))
                parsed["barcode"] = normalize_barcode(source.get("barcode"))
                parsed["base_unit_name"] = validate_name(source.get("base_unit_name") or parsed["unit"], "Unidad base", max_length=30)
            except Exception as error:
                errors.append(str(error))

            row = ImportBatchRow(
                batch_id=batch.id,
                row_number=row_number,
                source_data=source,
                errors={"errors": errors},
                is_valid=not errors,
            )
            if errors:
                all_valid = False
            db.session.add(row)

        batch.status = "ready" if all_valid and batch.rows else "preview"
        record_event("importaciones", "importacion_csv_previsualizada", f"{filename} · lote {batch.id}", actor=actor_id)
        db.session.commit()
        return batch

    try:
        workbook = load_workbook(file_storage, data_only=True)
        sheet = workbook.active
    except Exception as error:
        raise ValueError("No se pudo leer el archivo Excel.") from error

    headers = _headers(sheet)
    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        raise ValueError("Faltan columnas obligatorias: " + ", ".join(missing))

    batch = ImportBatch(filename=filename, status="preview", created_by=actor_id, created_at=utc_now())
    db.session.add(batch)
    db.session.flush()

    all_valid = True
    for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), start=2):
        if not any(value is not None for value in values):
            continue
        source = {name: _json_value(values[column - 1]) for name, column in headers.items()}
        errors = []
        parsed = {}
        try:
            code = str(source.get("code") or "").strip()
            if not code or len(code) > 40:
                raise ValueError("Código obligatorio (máximo 40 caracteres).")
            parsed["code"] = code
            parsed["name"] = validate_name(source.get("name"), "Nombre", max_length=120)
            parsed["category"] = validate_name(source.get("category") or "General", "Categoría", max_length=60)
            parsed["unit"] = validate_name(source.get("unit") or "unidad", "Unidad", max_length=20)
            parsed["stock"] = strict_integer(source.get("stock", 0), "Stock", minimum=0)
            parsed["minimum"] = strict_integer(source.get("minimum", 0), "Stock mínimo", minimum=0)
            parsed["cost"] = decimal_14_4(source.get("cost", 0), "Costo", minimum=Decimal("0"))
            parsed["price"] = decimal_12_2(source.get("price", 0), "Precio", minimum=Decimal("0"))
            parsed["barcode"] = normalize_barcode(source.get("barcode"))
            parsed["base_unit_name"] = validate_name(source.get("base_unit_name") or parsed["unit"], "Unidad base", max_length=30)
        except Exception as error:
            errors.append(str(error))

        row = ImportBatchRow(
            batch_id=batch.id,
            row_number=row_number,
            source_data=source,
            errors={"errors": errors},
            is_valid=not errors,
        )
        if errors:
            all_valid = False
        db.session.add(row)

    batch.status = "ready" if all_valid and batch.rows else "preview"
    record_event("importaciones", "importacion_excel_previsualizada", f"{filename} · lote {batch.id}", actor=actor_id)
    db.session.commit()
    return batch


def list_preview(batch_id):
    batch = db.session.get(ImportBatch, batch_id)
    if batch is None:
        raise LookupError("No se encontró el lote de importación.")
    rows = db.session.scalars(db.select(ImportBatchRow).where(ImportBatchRow.batch_id == batch_id).order_by(ImportBatchRow.row_number)).all()
    return {
        "id": batch.id,
        "filename": batch.filename,
        "status": batch.status,
        "rows": [{"row_number": row.row_number, "source_data": row.source_data, "errors": row.errors, "is_valid": row.is_valid} for row in rows],
    }


def confirm_excel(batch_id, actor_id):
    try:
        batch = db.session.execute(db.select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()).scalar_one_or_none()
        if batch is None:
            raise LookupError("No se encontró el lote de importación.")
        if batch.status != "ready":
            raise ValueError("El lote no está listo. Corrige la previsualización antes de confirmar.")

        rows = db.session.scalars(db.select(ImportBatchRow).where(ImportBatchRow.batch_id == batch_id).order_by(ImportBatchRow.row_number)).all()
        if not rows or any(not row.is_valid for row in rows):
            raise ValueError("El lote contiene filas inválidas y no puede confirmarse.")

        for row in rows:
            source = row.source_data
            code = str(source["code"]).strip()
            product = db.session.execute(db.select(Product).where(Product.code == code).with_for_update()).scalar_one_or_none()
            stock = strict_integer(source["stock"], "Stock", minimum=0)
            minimum = strict_integer(source["minimum"], "Stock mínimo", minimum=0)
            cost = decimal_14_4(source["cost"], "Costo", minimum=Decimal("0"))
            price = decimal_12_2(source["price"], "Precio", minimum=Decimal("0"))
            name = validate_name(source["name"], "Nombre", max_length=120)
            barcode = normalize_barcode(source.get("barcode"))

            if product is None:
                product = Product(
                    code=code,
                    name=name,
                    category=str(source.get("category") or "General")[:60],
                    unit=str(source.get("unit") or "unidad")[:20],
                    stock=Decimal(stock),
                    stock_base_units=stock,
                    minimum=Decimal(minimum),
                    minimum_base_units=max(1, minimum),
                    base_unit_name=str(source.get("base_unit_name") or "unidad")[:30],
                    cost=cost,
                    price=price,
                    barcode=barcode,
                    active=True,
                )
                db.session.add(product)
                db.session.flush()
                if stock:
                    db.session.add(InventoryMovement(
                        product_code=code,
                        kind="APERTURA",
                        quantity=Decimal(stock),
                        unit_cost=cost,
                        reference=f"IMP-{batch.id}-{row.row_number}",
                        note="Carga masiva Excel",
                        occurred_at=utc_now(),
                        user_id=actor_id,
                        presentation_quantity=stock,
                        base_unit_delta=stock,
                        exchange_rate_snapshot=None,
                    ))
            else:
                if not product.active:
                    raise ValueError(f"El producto {code} está archivado y no puede importarse.")
                product.name = name
                product.category=str(source.get("category") or "General")[:60]
                product.unit=str(source.get("unit") or "unidad")[:20]
                product.minimum=Decimal(minimum)
                product.minimum_base_units=max(1, minimum)
                product.base_unit_name=str(source.get("base_unit_name") or "unidad")[:30]
                product.cost=cost
                product.price=price
                product.barcode=barcode

                delta = stock - product_stock_base_units(product)
                set_product_stock_base_units(product, stock)
                if delta:
                    db.session.add(InventoryMovement(
                        product_code=code,
                        kind="AJUSTE",
                        quantity=Decimal(delta),
                        unit_cost=cost,
                        reference=f"IMP-{batch.id}-{row.row_number}",
                        note="Reconciliación mediante carga Excel",
                        occurred_at=utc_now(),
                        user_id=actor_id,
                        presentation_quantity=abs(delta),
                        base_unit_delta=delta,
                    ))

        batch.status = "applied"
        batch.applied_at = utc_now()
        record_event("importaciones", "importacion_excel_aplicada", f"lote {batch.id} · {len(rows)} filas", actor=actor_id)
        db.session.commit()
        return batch
    except IntegrityError as error:
        db.session.rollback()
        batch = db.session.get(ImportBatch, batch_id)
        if batch:
            batch.status = "failed"
            record_event("importaciones", "importacion_excel_fallida", str(error).replace("\n", " ")[:1000], actor=actor_id)
            db.session.commit()
        raise ValueError("La importación no pudo aplicarse por una colisión de datos.") from error
    except Exception:
        db.session.rollback()
        raise
