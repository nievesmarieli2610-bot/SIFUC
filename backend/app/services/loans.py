from datetime import date, timedelta, timezone
import os
import csv
import io
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError

from app.models import EquipmentLoan, ImportBatch, ImportBatchRow, LoanableEquipment, User, db
from app.services.audit import record_event
from app.services.accounting import parse_date_range
from app.services.bcv_service import require_report_rates_available
from app.services.common import business_midnight_utc, utc_now
from app.services.sales import next_document


EQUIPMENT_STATES = ("Bueno", "Dañado", "Reparar", "Desincorporar")
EQUIPMENT_AVAILABILITY = ("DISPONIBLE", "PRESTADO", "EN REPARACIÓN", "DESINCORPORADO")
EQUIPMENT_TYPES = ("CPU/Desktop", "Impresora", "UPS/Regulador", "Periféricos/Componentes", "Otros")
EQUIPMENT_LOCATIONS = ("Almacén de Administración", "Oficina Principal", "Depósito")


def _parse_date(value, field):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise ValueError(f"{field} debe tener formato AAAA-MM-DD.") from None


def serialize_equipment(equipment):
    return {
        "id": equipment.id,
        "code": equipment.code,
        "name": equipment.name,
        "manufacturer": equipment.manufacturer,
        "type": equipment.equipment_type,
        "model": equipment.model,
        "serial_number": equipment.serial_number,
        "serial_uc": equipment.serial_uc,
        "inventory_number": equipment.inventory_number,
        "state": equipment.state,
        "location": equipment.location,
        "alternate_user": equipment.alternate_user,
        "quantity_reference": equipment.quantity_reference,
        "technical_description": equipment.technical_description,
        "condition_notes": equipment.condition_notes,
        "observations": equipment.observations,
        "availability": equipment.availability,
    }


def serialize_loan(loan):
    return {
        "id": loan.id,
        "number": loan.number,
        "equipment_id": loan.equipment_id,
        "equipment_code": loan.equipment_code_snapshot,
        "equipment_name": loan.equipment_name_snapshot,
        "equipment_details": loan.equipment_details_snapshot,
        "equipment_manufacturer": loan.equipment.manufacturer if loan.equipment else "",
        "equipment_model": loan.equipment.model if loan.equipment else "",
        "equipment_serial_uc": loan.equipment.serial_uc if loan.equipment else "",
        "equipment_serial_number": loan.equipment.serial_number if loan.equipment else "",
        "equipment_inventory_number": loan.equipment.inventory_number if loan.equipment else "",
        "equipment_state": loan.equipment.state if loan.equipment else "",
        "delivered_by": loan.deliverer_name_snapshot,
        "recipient_name": loan.recipient_name,
        "recipient_identity": loan.recipient_identity,
        "recipient_contact": loan.recipient_contact,
        "loaned_at": loan.loaned_at.strftime("%Y-%m-%d %H:%M"),
        "expected_return_date": loan.expected_return_date.isoformat() if loan.expected_return_date else "",
        "status": loan.status,
        "returned_at": loan.returned_at.strftime("%Y-%m-%d %H:%M") if loan.returned_at else "",
        "condition_at_delivery": loan.condition_at_delivery,
        "condition_at_return": loan.condition_at_return,
        "delivery_location": loan.delivery_location,
        "observations": loan.observations,
    }


def list_equipment(state=None, availability=None, location=None, search=None, date_from=None, date_to=None):
    query = db.select(LoanableEquipment)
    if state and state in EQUIPMENT_STATES:
        query = query.where(LoanableEquipment.state == state)
    if availability and availability in {"DISPONIBLE", "PRESTADO"}:
        query = query.where(LoanableEquipment.availability == availability)
    if location:
        query = query.where(LoanableEquipment.location == location)
    if search:
        term = f"%{str(search).strip().lower()}%"
        query = query.where(or_(
            LoanableEquipment.serial_uc.ilike(term),
            LoanableEquipment.serial_number.ilike(term),
            LoanableEquipment.inventory_number.ilike(term),
            LoanableEquipment.code.ilike(term),
        ))
    if date_from:
        query = query.where(LoanableEquipment.created_at >= date_from)
    if date_to:
        query = query.where(LoanableEquipment.created_at < date_to)
    rows = db.session.scalars(query.order_by(LoanableEquipment.name, LoanableEquipment.code)).all()
    return [serialize_equipment(item) for item in rows]


def list_loans(date_from=None, date_to=None, state=None, availability=None, location=None, search=None):
    query = db.select(EquipmentLoan).join(LoanableEquipment)
    if state and state in EQUIPMENT_STATES:
        query = query.where(LoanableEquipment.state == state)
    if availability and availability in {"DISPONIBLE", "PRESTADO"}:
        query = query.where(LoanableEquipment.availability == availability)
    if location:
        query = query.where(LoanableEquipment.location == location)
    if search:
        term = f"%{str(search).strip().lower()}%"
        query = query.where(or_(
            LoanableEquipment.serial_uc.ilike(term),
            LoanableEquipment.serial_number.ilike(term),
            LoanableEquipment.inventory_number.ilike(term),
            LoanableEquipment.code.ilike(term),
            EquipmentLoan.equipment_code_snapshot.ilike(term),
            EquipmentLoan.equipment_name_snapshot.ilike(term),
        ))
    if date_from or date_to:
        loaned_in_range = []
        returned_in_range = []
        if date_from:
            loaned_in_range.append(EquipmentLoan.loaned_at >= date_from)
            returned_in_range.append(EquipmentLoan.returned_at >= date_from)
        if date_to:
            loaned_in_range.append(EquipmentLoan.loaned_at < date_to)
            returned_in_range.append(EquipmentLoan.returned_at < date_to)
        query = query.where(or_(
            and_(*loaned_in_range),
            and_(EquipmentLoan.returned_at.is_not(None), *returned_in_range),
        ))
    rows = db.session.scalars(
        query.order_by(EquipmentLoan.loaned_at.desc(), EquipmentLoan.id.desc())
    ).all()
    return [serialize_loan(item) for item in rows]


def list_equipment_movements(start, end):
    start_day, end_day = parse_date_range(start, end)
    require_report_rates_available(start_day, end_day)
    start_at = business_midnight_utc(start_day)
    end_at = business_midnight_utc(end_day + timedelta(days=1))
    loans = db.session.scalars(
        db.select(EquipmentLoan)
        .where(
            or_(
                and_(
                    EquipmentLoan.loaned_at >= start_at,
                    EquipmentLoan.loaned_at < end_at,
                ),
                and_(
                    EquipmentLoan.returned_at.is_not(None),
                    EquipmentLoan.returned_at >= start_at,
                    EquipmentLoan.returned_at < end_at,
                ),
            )
        )
        .order_by(EquipmentLoan.loaned_at, EquipmentLoan.id)
    ).all()
    business_timezone = ZoneInfo(os.environ.get("TIMEZONE", "America/Caracas"))
    movements = []

    def append_movement(loan, occurred_at, movement_type, condition):
        local_time = occurred_at.replace(tzinfo=timezone.utc).astimezone(business_timezone)
        movements.append({
            "date": local_time.strftime("%Y-%m-%d %H:%M"),
            "sort_date": local_time,
            "type": movement_type,
            "loan_number": loan.number,
            "equipment_code": loan.equipment_code_snapshot,
            "equipment_name": loan.equipment_name_snapshot,
            "recipient_name": loan.recipient_name,
            "recipient_identity": loan.recipient_identity,
            "recipient_contact": loan.recipient_contact,
            "delivered_by": loan.deliverer_name_snapshot,
            "status": loan.status,
            "condition": condition or "",
        })

    for loan in loans:
        if start_at <= loan.loaned_at < end_at:
            append_movement(loan, loan.loaned_at, "SALIDA · PRÉSTAMO", loan.condition_at_delivery)
        if loan.returned_at and start_at <= loan.returned_at < end_at:
            append_movement(loan, loan.returned_at, "ENTRADA · DEVOLUCIÓN", loan.condition_at_return)

    movements.sort(key=lambda item: (
        item["sort_date"],
        item["loan_number"],
        0 if item["type"].startswith("SALIDA") else 1,
    ))
    for movement in movements:
        movement.pop("sort_date")
    status_rows = db.session.scalars(
        db.select(LoanableEquipment).order_by(
            LoanableEquipment.state,
            LoanableEquipment.location,
            LoanableEquipment.name,
            LoanableEquipment.code,
        )
    ).all()
    grouped_status = []
    for equipment in status_rows:
        grouped_status.append({
            "code": equipment.code,
            "name": equipment.name,
            "manufacturer": equipment.manufacturer,
            "model": equipment.model,
            "serial_uc": equipment.serial_uc,
            "serial_number": equipment.serial_number,
            "inventory_number": equipment.inventory_number,
            "state": equipment.state,
            "location": equipment.location,
            "availability": equipment.availability,
            "active_office": equipment.availability != "DESINCORPORADO",
        })
    return {
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "movements": movements,
        "equipment_status": grouped_status,
        "summary": {
            "exits": sum(item["type"].startswith("SALIDA") for item in movements),
            "entries": sum(item["type"].startswith("ENTRADA") for item in movements),
            "total": len(movements),
        },
    }


def get_loan(loan_id):
    loan = db.session.get(EquipmentLoan, loan_id)
    return serialize_loan(loan) if loan else None


def preview_equipment_csv(file_storage, actor_id):
    if file_storage is None:
        raise ValueError("Selecciona un archivo CSV.")
    filename = (file_storage.filename or "").strip()
    if not filename.lower().endswith(".csv"):
        raise ValueError("El archivo debe tener extensión .csv.")
    try:
        text = file_storage.read().decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        source_rows = list(reader)
    except Exception as error:
        raise ValueError("No se pudo leer el archivo CSV.") from error
    if not source_rows:
        raise ValueError("El CSV no contiene filas.")

    batch = ImportBatch(filename=filename, status="preview", created_by=actor_id, created_at=utc_now())
    db.session.add(batch)
    db.session.flush()
    all_valid = True
    for row_number, source in enumerate(source_rows, start=2):
        normalized = {str(key).strip().lower(): str(value).strip() for key, value in source.items() if key}
        errors = []
        code = normalized.get("codigo") or normalized.get("code") or ""
        name = normalized.get("nombre") or normalized.get("name") or ""
        state = normalized.get("estado") or normalized.get("state") or "Bueno"
        if state not in EQUIPMENT_STATES:
            state = "Bueno"
            errors.append("Estado ambiguo; corrige el menú antes de confirmar.")
        if not code or len(code) > 60:
            errors.append("Código obligatorio, máximo 60 caracteres.")
        if not name or len(name) > 150:
            errors.append("Nombre obligatorio, máximo 150 caracteres.")
        if db.session.scalar(db.select(LoanableEquipment.id).where(LoanableEquipment.code == code.strip().upper()).limit(1)):
            errors.append("El código ya existe.")
        normalized["estado"] = state
        row = ImportBatchRow(
            batch_id=batch.id,
            row_number=row_number,
            source_data=normalized,
            errors={"errors": errors},
            is_valid=not errors,
        )
        db.session.add(row)
        all_valid = all_valid and not errors
    batch.status = "ready" if all_valid else "preview"
    record_event("prestamos", "importacion_equipos_previsualizada", f"{filename} · lote {batch.id}", actor=actor_id)
    db.session.commit()
    return batch


def list_equipment_import_preview(batch_id):
    batch = db.session.get(ImportBatch, batch_id)
    if batch is None:
        raise LookupError("No se encontró el lote de importación.")
    rows = db.session.scalars(
        db.select(ImportBatchRow).where(ImportBatchRow.batch_id == batch_id).order_by(ImportBatchRow.row_number)
    ).all()
    return {
        "id": batch.id,
        "filename": batch.filename,
        "status": batch.status,
        "rows": [{
            "row_number": row.row_number,
            "source_data": row.source_data,
            "errors": row.errors,
            "is_valid": row.is_valid,
        } for row in rows],
    }


def confirm_equipment_csv(batch_id, corrections, actor_id):
    batch = db.session.execute(
        db.select(ImportBatch).where(ImportBatch.id == batch_id).with_for_update()
    ).scalar_one_or_none()
    if batch is None:
        raise LookupError("No se encontró el lote de importación.")
    if batch.status == "applied":
        raise ValueError("El lote ya fue aplicado.")
    rows = db.session.scalars(
        db.select(ImportBatchRow).where(ImportBatchRow.batch_id == batch_id).order_by(ImportBatchRow.row_number)
    ).all()
    try:
        for row in rows:
            source = dict(row.source_data)
            corrected = corrections.get(str(row.row_number))
            state = corrected if corrected in EQUIPMENT_STATES else source.get("estado")
            if state not in EQUIPMENT_STATES:
                raise ValueError(f"La fila {row.row_number} tiene un estado inválido.")
            code = str(source.get("codigo") or source.get("code") or "").strip().upper()
            name = str(source.get("nombre") or source.get("name") or "").strip()
            if not code or not name:
                raise ValueError(f"La fila {row.row_number} no tiene código o nombre.")
            if db.session.scalar(db.select(LoanableEquipment.id).where(LoanableEquipment.code == code).limit(1)):
                raise ValueError(f"El código {code} ya existe.")
            equipment = LoanableEquipment(
                code=code,
                name=name,
                manufacturer=str(source.get("fabricante") or source.get("manufacturer") or "").strip()[:150],
                equipment_type=str(source.get("tipo") or source.get("type") or "Otros").strip()[:60],
                model=str(source.get("modelo") or source.get("model") or "").strip()[:150],
                serial_number=str(source.get("numero_serie") or source.get("serial_number") or "").strip()[:100],
                serial_uc=str(source.get("serial_uc") or "").strip()[:100],
                inventory_number=str(source.get("numero_inventario") or source.get("inventory_number") or "").strip()[:100],
                state=state,
                location=str(source.get("lugar") or source.get("location") or "").strip()[:150],
                alternate_user=str(source.get("usuario_alternativo") or source.get("alternate_user") or "").strip()[:150],
                quantity_reference=str(source.get("referencia_cantidad") or source.get("quantity_reference") or "").strip()[:100],
                technical_description=str(source.get("descripcion_tecnica") or "").strip()[:5000],
                condition_notes=str(source.get("observaciones_estado") or "").strip()[:500],
                observations=str(source.get("observaciones") or "").strip()[:5000],
                availability="DESINCORPORADO" if state == "Desincorporar" else "DISPONIBLE",
                created_at=utc_now(),
                updated_at=utc_now(),
            )
            db.session.add(equipment)
        db.session.flush()
        batch.status = "applied"
        batch.applied_at = utc_now()
        record_event("prestamos", "importacion_equipos_aplicada", f"lote {batch.id} · {len(rows)} equipos", actor=actor_id)
        db.session.commit()
        return batch
    except Exception:
        db.session.rollback()
        raise


def create_equipment(payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del equipo no son válidos.")
    code = str(payload.get("code") or "").strip().upper()[:60]
    name = str(payload.get("name") or "").strip()[:150]
    if not code or not name:
        raise ValueError("El código y nombre del equipo son obligatorios.")
    state = str(payload.get("state") or "Bueno").strip()
    if state not in EQUIPMENT_STATES:
        raise ValueError("El estado del equipo no es válido.")
    equipment_type = str(payload.get("type") or "Otros").strip()
    if equipment_type not in EQUIPMENT_TYPES:
        equipment_type = "Otros"
    location = str(payload.get("location") or "").strip()[:150]
    if db.session.scalar(db.select(LoanableEquipment.id).where(LoanableEquipment.code == code)):
        raise ValueError("Ya existe un equipo con ese código.")
    equipment = LoanableEquipment(
        code=code,
        name=name,
        manufacturer=str(payload.get("manufacturer") or "").strip()[:150],
        equipment_type=equipment_type,
        model=str(payload.get("model") or "").strip()[:150],
        serial_number=str(payload.get("serial_number") or "").strip()[:100],
        serial_uc=str(payload.get("serial_uc") or "").strip()[:100],
        inventory_number=str(payload.get("inventory_number") or "").strip()[:100],
        state=state,
        location=location,
        alternate_user=str(payload.get("alternate_user") or "").strip()[:150],
        quantity_reference=str(payload.get("quantity_reference") or "").strip()[:100],
        technical_description=str(payload.get("technical_description") or "").strip()[:5000],
        condition_notes=str(payload.get("condition_notes") or "").strip()[:500],
        observations=str(payload.get("observations") or "").strip()[:5000],
        availability="DISPONIBLE",
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    try:
        db.session.add(equipment)
        db.session.flush()
        record_event("prestamos", "equipo_prestable_creado", f"{code} · {name}", actor=actor_id)
        db.session.commit()
        return serialize_equipment(equipment)
    except IntegrityError as error:
        db.session.rollback()
        raise ValueError("Ya existe un equipo con ese código.") from error
    except Exception:
        db.session.rollback()
        raise

def create_loan(payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del préstamo no son válidos.")
    try:
        equipment_id = int(payload.get("equipment_id"))
        deliverer_id = int(actor_id)
    except (TypeError, ValueError):
        raise ValueError("El usuario autenticado o el equipo seleccionado no son válidos.") from None
    recipient_name = str(payload.get("recipient_name") or "").strip()[:150]
    recipient_identity = str(payload.get("recipient_identity") or "").strip()[:40]
    recipient_contact = str(payload.get("recipient_contact") or "").strip()[:120]
    if not recipient_name or not recipient_identity or not recipient_contact:
        raise ValueError("Nombre, identificación y teléfono o departamento del receptor son obligatorios.")
    try:
        equipment = db.session.execute(
            db.select(LoanableEquipment)
            .where(LoanableEquipment.id == equipment_id)
            .with_for_update()
        ).scalar_one_or_none()
        if equipment is None:
            raise LookupError("No se encontró el equipo.")
        active_loan_id = db.session.scalar(
            db.select(EquipmentLoan.id).where(
                EquipmentLoan.equipment_id == equipment_id,
                EquipmentLoan.status == "PRESTADO",
            )
        )
        if equipment.availability != "DISPONIBLE" or active_loan_id is not None:
            raise ValueError("El equipo ya está prestado y no se puede volver a entregar.")
        deliverer = db.session.get(User, deliverer_id)
        if deliverer is None or not deliverer.is_active or deliverer.is_deleted:
            raise ValueError("El usuario entregador no está activo.")
        now = utc_now()
        loan = EquipmentLoan(
            number=next_document(db.session, "prestamos_equipos", "PE"),
            equipment=equipment,
            deliverer=deliverer,
            deliverer_name_snapshot=deliverer.full_name,
            recipient_name=recipient_name,
            recipient_identity=recipient_identity,
            recipient_contact=recipient_contact,
            equipment_code_snapshot=equipment.code,
            equipment_name_snapshot=equipment.name,
            equipment_details_snapshot=equipment.technical_description,
            loaned_at=now,
            expected_return_date=_parse_date(payload.get("expected_return_date"), "La fecha prevista de devolución"),
            status="PRESTADO",
            condition_at_delivery=str(payload.get("condition_at_delivery") or equipment.condition_notes).strip()[:500],
            delivery_location=str(payload.get("delivery_location") or "").strip()[:150],
            observations=str(payload.get("observations") or "").strip()[:5000],
            created_at=now,
        )
        equipment.availability = "PRESTADO"
        db.session.add(loan)
        db.session.flush()
        record_event("prestamos", "equipo_prestado", f"{loan.number} · {equipment.code}", actor=actor_id)
        db.session.commit()
        return serialize_loan(loan)
    except Exception:
        db.session.rollback()
        raise


def return_loan(loan_id, payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos de devolución no son válidos.")
    try:
        loan = db.session.execute(
            db.select(EquipmentLoan).where(EquipmentLoan.id == loan_id).with_for_update()
        ).scalar_one_or_none()
        if loan is None:
            raise LookupError("No se encontró el préstamo.")
        if loan.status != "PRESTADO":
            raise ValueError("El equipo ya figura como devuelto.")
        equipment = db.session.execute(
            db.select(LoanableEquipment)
            .where(LoanableEquipment.id == loan.equipment_id)
            .with_for_update()
        ).scalar_one_or_none()
        if equipment is None:
            raise RuntimeError("No se encontró el equipo asociado al préstamo.")
        return_condition = str(payload.get("condition_at_return") or "").strip()[:500]
        if not return_condition:
            raise ValueError("Describe la condición del equipo al devolverlo.")
        return_state = str(payload.get("state") or equipment.state).strip()
        if return_state not in EQUIPMENT_STATES:
            raise ValueError("El estado del equipo al devolver no es válido.")
        loan.status = "DEVUELTO"
        loan.returned_at = utc_now()
        loan.condition_at_return = return_condition
        if payload.get("observations"):
            note = str(payload["observations"]).strip()[:1000]
            loan.observations = f"{loan.observations}\nDevolución: {note}".strip()
        equipment.state = return_state
        if return_state == "Desincorporar":
            equipment.availability = "DESINCORPORADO"
        elif return_state == "Reparar":
            equipment.availability = "EN REPARACIÓN"
        else:
            equipment.availability = "DISPONIBLE"
        equipment.updated_at = utc_now()
        record_event("prestamos", "equipo_devuelto", f"{loan.number} · {equipment.code}", actor=actor_id)
        if return_state == "Desincorporar":
            record_event(
                "prestamos",
                "equipo_desincorporado",
                f"{equipment.code} · {equipment.name} · baja física registrada",
                actor=actor_id,
            )
        db.session.commit()
        return serialize_loan(loan)
    except Exception:
        db.session.rollback()
        raise
