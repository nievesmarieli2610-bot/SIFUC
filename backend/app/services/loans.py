from datetime import date, timedelta, timezone
import os
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError

from app.models import EquipmentLoan, LoanableEquipment, User, db
from app.services.audit import record_event
from app.services.accounting import parse_date_range
from app.services.bcv_service import require_report_rates_available
from app.services.common import business_midnight_utc, utc_now
from app.services.sales import next_document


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
        "technical_description": equipment.technical_description,
        "condition_notes": equipment.condition_notes,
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


def list_equipment():
    rows = db.session.scalars(
        db.select(LoanableEquipment).order_by(LoanableEquipment.name, LoanableEquipment.code)
    ).all()
    return [serialize_equipment(item) for item in rows]


def list_loans():
    rows = db.session.scalars(
        db.select(EquipmentLoan).order_by(EquipmentLoan.loaned_at.desc(), EquipmentLoan.id.desc())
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
    return {
        "start_date": start_day.isoformat(),
        "end_date": end_day.isoformat(),
        "movements": movements,
        "summary": {
            "exits": sum(item["type"].startswith("SALIDA") for item in movements),
            "entries": sum(item["type"].startswith("ENTRADA") for item in movements),
            "total": len(movements),
        },
    }


def get_loan(loan_id):
    loan = db.session.get(EquipmentLoan, loan_id)
    return serialize_loan(loan) if loan else None


def create_equipment(payload, actor_id):
    if not isinstance(payload, dict):
        raise ValueError("Los datos del equipo no son válidos.")
    code = str(payload.get("code") or "").strip().upper()[:60]
    name = str(payload.get("name") or "").strip()[:150]
    if not code or not name:
        raise ValueError("El código y nombre del equipo son obligatorios.")
    if db.session.scalar(db.select(LoanableEquipment.id).where(LoanableEquipment.code == code)):
        raise ValueError("Ya existe un equipo con ese código.")
    equipment = LoanableEquipment(
        code=code,
        name=name,
        technical_description=str(payload.get("technical_description") or "").strip()[:5000],
        condition_notes=str(payload.get("condition_notes") or "").strip()[:500],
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
        loan.status = "DEVUELTO"
        loan.returned_at = utc_now()
        loan.condition_at_return = return_condition
        if payload.get("observations"):
            note = str(payload["observations"]).strip()[:1000]
            loan.observations = f"{loan.observations}\nDevolución: {note}".strip()
        equipment.availability = "DISPONIBLE"
        equipment.updated_at = utc_now()
        record_event("prestamos", "equipo_devuelto", f"{loan.number} · {equipment.code}", actor=actor_id)
        db.session.commit()
        return serialize_loan(loan)
    except Exception:
        db.session.rollback()
        raise
