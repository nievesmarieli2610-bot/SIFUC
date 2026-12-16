import os
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from werkzeug.security import check_password_hash, generate_password_hash

from app import create_app
from app.models import (
    AdminPermission,
    AuditEvent,
    Company,
    EquipmentLoan,
    ExchangeRate,
    Invoice,
    InvoiceItem,
    InvoicePayment,
    InvoicePaymentReversal,
    InvoicePaymentRefund,
    InventoryMovement,
    LoanableEquipment,
    PasswordResetToken,
    Product,
    ProductBarcode,
    PurchaseItem,
    ServerSessionRecord,
    Supplier,
    SupplierProduct,
    Sequence,
    User,
    db,
    PERMISSION_KEYS,
)
from app.services.common import business_now, business_today, utc_now
from app.services.administration import get_company, update_company
from app.services.bcv_service import current_rate, parse_official_rate, sync_official_rate
from app.services.accounting import build_report, financial_metrics, inventory_snapshot
from app.services.cash import cash_overview
from app.services.email import EmailDeliveryError
from app.services.catalog import adjust_stock, archive_product, list_inventory_movements, save_product
from app.services.inventory_catalog import create_product_presentation
from app.services.purchases import create_purchase
from app.services.sales import create_invoice, void_invoice
from app.services.security import hash_password_reset_token
from migrate import migration_008, migration_013


@pytest.fixture()
def app():
    database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url:
        pytest.skip("Set TEST_DATABASE_URL to run MySQL integration tests.")
    application = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": database_url,
        "BCV_SYNC_ON_READ": False,
        "SECRET_KEY": "test-secret-key-not-for-production",
    })
    with application.app_context():
        db.drop_all()
        db.create_all()
        with db.engine.begin() as connection:
            migration_013(connection)
        root = User(
            username="root",
            email="root@example.test",
            full_name="Root Test",
            password_hash=generate_password_hash("test-root-password"),
            role="root",
            must_change_password=False,
        )
        admin = User(
            username="admin",
            email="admin@example.test",
            full_name="Admin Test",
            password_hash=generate_password_hash("test-admin-password"),
            role="admin",
            must_change_password=False,
        )
        admin.permissions.extend(AdminPermission(permission=key) for key in PERMISSION_KEYS)
        db.session.add_all([root, admin])
        db.session.flush()
        db.session.add(Company(
            id=1,
            name="Fundaprofaces Test",
            address="Valencia",
            phone="",
            email="test@example.test",
            ticket_message="Gracias",
            payment_destinations={},
            updated_at=utc_now(),
        ))
        db.session.add(ExchangeRate(
            date=business_today(),
            usd_to_ves=Decimal("40.0000"),
            source="manual_override",
            status="active",
            user_id=root.id,
            created_at=utc_now(),
            observed_at=utc_now(),
        ))
        product = Product(
            code="TEST-001",
            name="Producto de prueba",
            category="Prueba",
            unit="unidad",
            stock=Decimal("5.0000"),
            stock_base_units=5,
            minimum=Decimal("1.0000"),
            minimum_base_units=1,
            cost=Decimal("2.0000"),
            price=Decimal("10.00"),
            active=True,
        )
        db.session.add(product)
        db.session.flush()
        db.session.add(InventoryMovement(
            product_code=product.code,
            kind="APERTURA",
            quantity=product.stock,
            unit_cost=product.cost,
            reference="AP-TEST-001",
            note="Saldo inicial de prueba",
            occurred_at=utc_now(),
            user_id=root.id,
        ))
        db.session.add_all(Sequence(name=name, value=0) for name in ("facturas", "compras", "cierres"))
        db.session.commit()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.mark.parametrize(
    ("table", "operation", "column"),
    [
        ("movimientos_inventario", "UPDATE", "motivo"),
        ("movimientos_inventario", "DELETE", None),
        ("auditoria", "UPDATE", "accion"),
        ("auditoria", "DELETE", None),
    ],
)
def test_mysql_rejects_changes_to_kardex_and_audit(app, table, operation, column):
    with app.app_context():
        if table == "auditoria":
            user = db.session.scalar(db.select(User).where(User.username == "root"))
            row = AuditEvent(
                user_id=user.id,
                username=user.username,
                role=user.role,
                module="pruebas",
                action="registro_inmutable",
            )
            db.session.add(row)
            db.session.commit()
        else:
            row = db.session.scalar(db.select(InventoryMovement))

        statement = (
            f"UPDATE {table} SET {column} = {column} WHERE id = :id"
            if operation == "UPDATE"
            else f"DELETE FROM {table} WHERE id = :id"
        )
        with pytest.raises(DBAPIError):
            db.session.execute(text(statement), {"id": row.id})
        db.session.rollback()


def test_blocked_rate_stops_purchases_conversions_and_reports(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        db.session.add(ExchangeRate(
            date=business_today(),
            usd_to_ves=Decimal("39.0000"),
            source="bcv_api",
            status="blocked_drop",
            user_id=root.id,
            created_at=utc_now(),
            observed_at=utc_now(),
        ))
        db.session.commit()

        with pytest.raises(ValueError, match="tasa BCV"):
            create_purchase({
                "supplier": "Proveedor de prueba",
                "items": [{"code": "TEST-001", "quantity": 1, "unit_cost": "1.0000"}],
            }, root.id)
        with pytest.raises(ValueError, match="bloqueada"):
            create_product_presentation("TEST-001", {
                "name": "Presentación bloqueada",
                "conversion_factor": 2,
                "cost_usd": "1.0000",
                "pricing_mode": "formula",
                "margin_percent": "10",
            }, root.id)
        with pytest.raises(ValueError, match="tasa del"):
            build_report(business_today().isoformat(), business_today().isoformat())


def test_costs_keep_four_decimal_places_through_purchase(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        purchase = create_purchase({
            "supplier": "Proveedor de precisión",
            "items": [{"code": "TEST-001", "quantity": 1, "unit_cost": "1.2345"}],
        }, root.id)
        assert purchase["total"] == Decimal("1.23")
        product = db.session.get(Product, "TEST-001")
        item = db.session.scalar(db.select(PurchaseItem).where(
            PurchaseItem.purchase_number == purchase["number"]
        ))
        assert product.cost == Decimal("1.8724")
        assert item.unit_cost == Decimal("1.2345")


def test_save_product_rejects_barcode_used_by_another_product(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        save_product({
            "code": "LEGACY-BARCODE",
            "name": "Producto con código legado",
            "category": "Prueba",
            "unit": "unidad",
            "cost": "1.0000",
            "price": "2.0000",
            "minimum": 0,
            "stock": 0,
            "barcode": "LEGACY123",
        }, root.id)
        with pytest.raises(ValueError, match="ya está asignado"):
            save_product({
                "code": "DUPLICATE-LEGACY",
                "name": "Producto duplicado",
                "category": "Prueba",
                "unit": "unidad",
                "cost": "1.0000",
                "price": "2.0000",
                "minimum": 0,
                "stock": 0,
                "barcode": "LEGACY123",
            }, root.id)

        db.session.add(ProductBarcode(
            barcode="PRESENTATION123",
            product_code="TEST-001",
        ))
        db.session.commit()
        with pytest.raises(ValueError, match="ya está asignado"):
            save_product({
                "code": "DUPLICATE-PRESENTATION",
                "name": "Producto duplicado",
                "category": "Prueba",
                "unit": "unidad",
                "cost": "1.0000",
                "price": "2.0000",
                "minimum": 0,
                "stock": 0,
                "barcode": "PRESENTATION123",
            }, root.id)


def test_archive_product_requires_zero_stock(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        save_product({
            "code": "ARCHIVE-001",
            "name": "Producto por archivar",
            "category": "Prueba",
            "unit": "unidad",
            "cost": "1.0000",
            "price": "2.0000",
            "minimum": 0,
            "stock": 1,
            "reason": "Existencia inicial",
        }, root.id)
        with pytest.raises(ValueError, match="existencia a cero"):
            archive_product("ARCHIVE-001", root.id)

        adjust_stock({
            "code": "ARCHIVE-001",
            "kind": "AJUSTE",
            "direction": "salida",
            "quantity": 1,
            "reason": "Llevar existencia a cero",
        }, root.id)
        archive_product("ARCHIVE-001", root.id)
        assert db.session.get(Product, "ARCHIVE-001").active is False


@pytest.mark.parametrize("direction", [None, "arriba"])
def test_adjust_stock_requires_explicit_direction_for_adjustment(app, direction):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        payload = {
            "code": "TEST-001",
            "kind": "AJUSTE",
            "quantity": 1,
            "reason": "Ajuste inválido",
        }
        if direction is not None:
            payload["direction"] = direction
        with pytest.raises(ValueError, match="direction"):
            adjust_stock(payload, root.id)
        assert db.session.get(Product, "TEST-001").stock == Decimal("5.0000")


def test_inventory_movement_list_filters_product_in_sql(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        save_product({
            "code": "OTHER-001",
            "name": "Otro producto",
            "category": "Prueba",
            "unit": "unidad",
            "cost": "1.0000",
            "price": "2.0000",
            "minimum": 0,
            "stock": 1,
            "reason": "Existencia inicial",
        }, root.id)
        rows = list_inventory_movements(product_code="TEST-001")
        assert rows
        assert {row["product_code"] for row in rows} == {"TEST-001"}


def test_active_presentation_sale_purchase_and_void_preserve_operation_metadata(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        presentation = create_product_presentation("TEST-001", {
            "name": "Caja 10",
            "conversion_factor": 10,
            "cost_usd": "1.0000",
            "pricing_mode": "manual",
            "price_usd": "1.23",
        }, root.id)

        purchase = create_purchase({
            "supplier": "Proveedor presentación",
            "items": [
                {
                    "code": "TEST-001",
                    "presentation_id": presentation.id,
                    "quantity": 1,
                    "unit_cost": "1.2345",
                },
                {
                    "code": "TEST-001",
                    "presentation_id": presentation.id,
                    "quantity": 1,
                    "unit_cost": "1.2345",
                },
            ],
        }, root.id)
        purchase_item = db.session.scalar(db.select(PurchaseItem).where(
            PurchaseItem.purchase_number == purchase["number"]
        ))
        assert purchase_item.quantity == Decimal("20.0000")
        assert purchase_item.presentation_quantity == 2
        assert purchase_item.base_unit_delta == 20

        invoice, _ = create_invoice({
            "customer": "Cliente presentación",
            "items": [{
                "code": "TEST-001",
                "presentation_id": presentation.id,
                "quantity": 1,
            }],
            "payments": [{"method": "Efectivo USD", "amount": "1.23"}],
        }, root.id)
        invoice_item = db.session.scalar(db.select(InvoiceItem).where(
            InvoiceItem.invoice_number == invoice.number
        ))
        assert invoice_item.quantity == Decimal("10.0000")
        assert invoice_item.unit_price == Decimal("0.1230")
        assert invoice_item.quantity * invoice_item.unit_price == invoice_item.line_total

        void_invoice(invoice.number, "Anulación de prueba", root.id)
        cancellation = db.session.scalar(db.select(InventoryMovement).where(
            InventoryMovement.reference == invoice.number,
            InventoryMovement.kind == "ANULACION",
        ))
        assert cancellation.presentation_id == presentation.id
        assert cancellation.presentation_quantity == 1
        assert cancellation.base_unit_delta == 10
        assert cancellation.exchange_rate_snapshot == invoice.rate

        presentation.is_active = False
        db.session.commit()
        with pytest.raises(ValueError, match="no está activa"):
            create_purchase({
                "supplier": "Proveedor inactivo",
                "items": [{
                    "code": "TEST-001",
                    "presentation_id": presentation.id,
                    "quantity": 1,
                    "unit_cost": "1.2345",
                }],
            }, root.id)
        with pytest.raises(ValueError, match="no está activa"):
            create_invoice({
                "customer": "Cliente inactivo",
                "items": [{
                    "code": "TEST-001",
                    "presentation_id": presentation.id,
                    "quantity": 1,
                }],
                "payments": [{"method": "Efectivo USD", "amount": "1.23"}],
            }, root.id)


def test_purchase_repeated_presentations_reject_conflicting_costs(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        presentation = create_product_presentation("TEST-001", {
            "name": "Caja conflicto",
            "conversion_factor": 5,
            "cost_usd": "1.00",
            "pricing_mode": "manual",
            "price_usd": "2.00",
        }, root.id)
        with pytest.raises(ValueError, match="contradictorias"):
            create_purchase({
                "supplier": "Proveedor conflicto",
                "items": [
                    {
                        "code": "TEST-001",
                        "presentation_id": presentation.id,
                        "quantity": 1,
                        "unit_cost": "1.0000",
                    },
                    {
                        "code": "TEST-001",
                        "presentation_id": presentation.id,
                        "quantity": 1,
                        "unit_cost": "1.0001",
                    },
                ],
            }, root.id)


def test_inventory_snapshot_keeps_archived_product_with_historical_stock(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        product = Product(
            code="ARCH-001",
            name="Producto archivado",
            category="Prueba",
            unit="unidad",
            stock=Decimal("3.0000"),
            stock_base_units=3,
            minimum=Decimal("0"),
            minimum_base_units=1,
            cost=Decimal("2.0000"),
            price=Decimal("3.0000"),
            active=True,
        )
        db.session.add(product)
        db.session.flush()
        db.session.add(InventoryMovement(
            product_code=product.code,
            kind="APERTURA",
            quantity=Decimal("3.0000"),
            unit_cost=product.cost,
            reference="ARCH-HISTORICAL",
            note="Saldo inicial histórico",
            occurred_at=utc_now() - timedelta(days=1),
            user_id=root.id,
        ))
        db.session.commit()
        adjust_stock({
            "code": "ARCH-001",
            "kind": "AJUSTE",
            "direction": "salida",
            "quantity": 3,
            "reason": "Cerrar existencia antes de archivar",
        }, root.id)
        archive_product("ARCH-001", root.id)

        snapshot = inventory_snapshot(business_today() - timedelta(days=1))
        archived = next(item for item in snapshot["products"] if item["code"] == "ARCH-001")
        assert archived["stock"] == Decimal("3.0000")


def test_average_sale_counts_only_current_emitted_invoices(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        active_invoice, _ = create_invoice({
            "customer": "Factura vigente",
            "items": [{"code": "TEST-001", "quantity": 1}],
            "payments": [{"method": "Efectivo USD", "amount": "10.00"}],
        }, root.id)
        cancelled_invoice, _ = create_invoice({
            "customer": "Factura anulada",
            "items": [{"code": "TEST-001", "quantity": 1}],
            "payments": [{"method": "Efectivo USD", "amount": "10.00"}],
        }, root.id)
        void_invoice(cancelled_invoice.number, "Anulación de prueba", root.id)

        metrics = financial_metrics(business_today(), business_today())
        assert active_invoice.status == "EMITIDA"
        assert metrics["sales"] == Decimal("10.00")
        assert metrics["average_sale"] == Decimal("10.00")
        assert metrics["invoice_count"] == 1


def login(client, role="admin"):
    credentials = {
        "admin": ("admin@example.test", "test-admin-password"),
        "root": ("root@example.test", "test-root-password"),
    }
    email, password = credentials[role]
    return client.post("/", data={"email": email, "password": password}, follow_redirects=True)


def test_login_is_credential_based_and_root_cannot_operate(client):
    assert login(client, "root").status_code == 200
    assert b"role-switch" not in client.get("/dashboard").data
    assert client.get("/pos").status_code == 403
    assert client.post("/api/facturas", json={}).status_code == 403


def test_first_login_requires_password_change_and_hashes_the_new_password(client, app):
    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "admin"))
        admin.must_change_password = True
        db.session.commit()

    response = login(client)
    assert b"Cambia tu contrase\xc3\xb1a" in response.data
    rejected = client.post("/cambiar-clave", data={
        "password": "short",
        "confirmation": "short",
    })
    assert b"al menos 8 caracteres" in rejected.data

    changed = client.post("/cambiar-clave", data={
        "password": "new-secure-password",
        "confirmation": "new-secure-password",
    }, follow_redirects=True)
    assert changed.status_code == 200
    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "admin"))
        assert admin.must_change_password is False
        assert admin.password_hash != "new-secure-password"
        assert check_password_hash(admin.password_hash, "new-secure-password")


def test_password_change_revokes_all_user_sessions(client, app):
    second_client = app.test_client()
    login(client)
    login(second_client)

    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "admin"))
        user_id = admin.id
        sessions = db.session.scalars(
            db.select(ServerSessionRecord).where(ServerSessionRecord.user_id == user_id)
        ).all()
        assert len(sessions) == 2

    changed = client.post("/cambiar-clave", data={
        "password": "new-secure-password",
        "confirmation": "new-secure-password",
    })
    assert changed.status_code == 302
    assert changed.location.endswith("/")
    assert second_client.get("/dashboard").status_code == 302

    with app.app_context():
        admin = db.session.get(User, user_id)
        sessions = db.session.scalars(
            db.select(ServerSessionRecord).where(ServerSessionRecord.user_id == user_id)
        ).all()
        assert admin.session_version == 2
        assert sessions == []


def test_root_admin_password_reset_hashes_password_and_revokes_sessions(client, app):
    login(client, "root")
    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "admin"))
        admin_id = admin.id
        payload = {
            "name": admin.full_name,
            "email": admin.email,
            "username": admin.username,
            "permissions": [permission.permission for permission in admin.permissions],
            "password": "root-assigned-secure-password",
        }
        db.session.add(ServerSessionRecord(
            sid="existing-admin-session",
            data={"user_id": admin_id},
            expires_at=utc_now() + timedelta(hours=1),
            user_id=admin_id,
        ))
        db.session.commit()

    response = client.put(f"/api/usuarios/{admin_id}", json=payload)
    assert response.status_code == 204

    with app.app_context():
        admin = db.session.get(User, admin_id)
        db.session.refresh(admin)
        assert check_password_hash(admin.password_hash, "root-assigned-secure-password")
        assert admin.must_change_password is True
        assert admin.session_version == 2
        assert db.session.get(ServerSessionRecord, "existing-admin-session") is None


def test_deleted_users_are_deactivated_but_retained_with_actor(client, app):
    with app.app_context():
        admin = db.session.scalar(db.select(User).where(User.username == "admin"))
        admin_id = admin.id
        permission_count = len(admin.permissions)
        db.session.add(ServerSessionRecord(
            sid="deleted-admin-session",
            data={"user_id": admin_id},
            expires_at=utc_now() + timedelta(hours=1),
            user_id=admin_id,
        ))
        db.session.commit()

    login(client, "root")
    response = client.delete(f"/api/usuarios/{admin_id}")
    assert response.status_code == 204
    with app.app_context():
        admin = db.session.get(User, admin_id)
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        assert admin is not None
        assert admin.is_deleted is True
        assert admin.is_active is False
        assert admin.deleted_by == root.id
        assert admin.session_version == 2
        assert db.session.get(ServerSessionRecord, "deleted-admin-session") is None
        assert len(admin.permissions) == permission_count


def test_manual_bcv_sync_records_a_changed_rate_only_once(client, app, monkeypatch):
    class FakeResponse:
        text = '<div id="dolar"><div class="view-content">41,2500</div></div>'

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr("app.services.bcv_service.requests.get", lambda *args, **kwargs: FakeResponse())
    login(client)
    denied = client.post("/api/tasa/sincronizar")
    assert denied.status_code == 403
    client.post("/salir")
    login(client, "root")
    first = client.post("/api/tasa/sincronizar")
    assert first.status_code == 200, first.get_json()
    assert first.get_json()["rate"] == "41.2500"
    second = client.post("/api/tasa/sincronizar")
    assert second.status_code == 200, second.get_json()
    with app.app_context():
        rates = db.session.scalars(
            db.select(ExchangeRate).where(ExchangeRate.usd_to_ves == Decimal("41.2500"))
        ).all()
        assert len(rates) == 1
        assert rates[0].source == "bcv_api"
        assert rates[0].status == "active"


def test_official_bcv_parser_accepts_current_long_decimal_markup():
    html = '<div id="dolar"><div class="field-content"><strong>928,54540000</strong></div></div>'
    assert parse_official_rate(html) == Decimal("928.5454")


def test_bcv_sync_uses_fresh_official_mirror_when_bcv_tls_fails(app, monkeypatch):
    class FakeResponse:
        def __init__(self, text):
            self.text = text

        @staticmethod
        def raise_for_status():
            return None

    def fake_get(url, **_kwargs):
        if url.endswith("bcv.org.ve/"):
            import requests
            raise requests.exceptions.SSLError("untrusted test certificate")
        return FakeResponse(
            '{"moneda":"USD","fuente":"oficial","promedio":42.1250,'
            f'"fechaActualizacion":"{business_today().isoformat()}T00:00:00-04:00"}}'
        )

    monkeypatch.setattr("app.services.bcv_service.requests.get", fake_get)
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        result = sync_official_rate(root.id, force=True)
        assert result.rate == Decimal("42.1250")
        assert result.source == "DolarAPI (tasa oficial BCV)"
        assert result.source_date == business_today()
        assert result.blocked is False


def test_bcv_sync_cooldown_does_not_repeat_requests_within_ten_minutes(app, monkeypatch):
    class FakeResponse:
        text = '<div id="dolar"><strong>41,2500</strong></div>'

        @staticmethod
        def raise_for_status():
            return None

    requests_made = []
    monkeypatch.setattr("app.services.bcv_service._last_attempt", None)
    monkeypatch.setattr("app.services.bcv_service.time.monotonic", lambda: 1000.0)
    monkeypatch.setattr(
        "app.services.bcv_service.requests.get",
        lambda *args, **kwargs: requests_made.append(args[0]) or FakeResponse(),
    )

    with app.app_context():
        first = sync_official_rate()
        second = sync_official_rate()

    assert first.rate == Decimal("41.2500")
    assert second.rate is None
    assert "menos de 10 minutos" in second.error
    assert len(requests_made) == 1


def test_root_can_sync_and_authorize_rate_and_only_root_sees_sync_button(client, app, monkeypatch):
    class FakeResponse:
        text = '<div id="dolar"><strong>41,2500</strong></div>'

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr("app.services.bcv_service.requests.get", lambda *args, **kwargs: FakeResponse())
    login(client)
    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b'id="sync-rate-button"' not in dashboard.data
    client.post("/salir")
    login(client, "root")
    dashboard = client.get("/dashboard")
    assert dashboard.status_code == 200
    assert b'id="sync-rate-button"' in dashboard.data
    report = client.get("/reporte")
    assert report.status_code == 200
    assert report.data.count(b"Vista de impresi") == 1
    assert b"Vista previa de reporte / acta" not in report.data
    synchronized = client.post("/api/tasa/sincronizar")
    assert synchronized.status_code == 200, synchronized.get_json()
    assert synchronized.get_json()["source"] == "BCV oficial"
    manual = client.post("/api/tasa", json={
        "date": business_today().isoformat(),
        "rate": "42.5000",
    })
    assert manual.status_code == 200, manual.get_json()
    assert manual.get_json()["rate"] == "42.5000"


def test_company_payment_mobile_fields_normalize_and_keep_legacy_destinations(app):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        company = db.session.get(Company, 1)
        company.payment_destinations = {
            "Pago Móvil": {
                "bank": "Banco de Venezuela",
                "phone": "0412-123-4567",
                "identity": "v 12345678",
            },
            "Transferencia": {
                "bank": "Banco Mercantil",
                "account": "0105-0000-0000-0000000000",
            },
        }
        db.session.commit()

        initial = get_company()
        assert initial["payment_mobile"] == {
            "bank": "Banco de Venezuela",
            "bank_code": "",
            "phone": "04121234567",
            "identity": "V-12345678",
        }
        update_company({
            "name": company.name,
            "payment_mobile": {
                "bank": "Banco Central de Venezuela",
                "bank_code": "0102",
                "phone": "0414 765-4321",
                "identity": "j-123456789",
            },
        }, root.id)

        stored = db.session.get(Company, 1).payment_destinations
        assert stored["Pago Móvil"] == {
            "bank": "Banco Central de Venezuela",
            "bank_code": "0102",
            "phone": "04147654321",
            "identity": "J-123456789",
        }
        assert stored["Transferencia"] == {
            "bank": "Banco Mercantil",
            "account": "0105-0000-0000-0000000000",
        }


@pytest.mark.parametrize("payment_mobile", [
    {"bank": "Banco 123", "phone": "04121234567", "identity": "V-12345678"},
    {"bank": "Banco Nacional", "phone": "04131234567", "identity": "V-12345678"},
    {"bank": "Banco Nacional", "phone": "04121234567", "identity": "J-12345678"},
])
def test_company_payment_mobile_fields_reject_invalid_values(app, payment_mobile):
    with app.app_context():
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        with pytest.raises(ValueError):
            update_company({
                "name": "Fundaprofaces Test",
                "payment_mobile": payment_mobile,
            }, root.id)


def test_same_supplier_code_is_unique_but_other_suppliers_may_reuse_it(app):
    from sqlalchemy.exc import IntegrityError

    with app.app_context():
        suppliers = [Supplier(name=name, created_at=utc_now()) for name in ("Proveedor Uno", "Proveedor Dos")]
        product_two = Product(
            code="TEST-002",
            name="Segundo producto",
            category="Prueba",
            unit="unidad",
            stock=Decimal("0"),
            minimum=Decimal("0"),
            cost=Decimal("1.00"),
            price=Decimal("2.00"),
            active=True,
        )
        db.session.add_all([*suppliers, product_two])
        db.session.flush()
        db.session.add_all([
            SupplierProduct(supplier_id=suppliers[0].id, product_code="TEST-001", supplier_code="ABC-1"),
            SupplierProduct(supplier_id=suppliers[1].id, product_code="TEST-002", supplier_code="ABC-1"),
        ])
        db.session.commit()

        db.session.add(SupplierProduct(
            supplier_id=suppliers[0].id,
            product_code="TEST-002",
            supplier_code="ABC-1",
        ))
        with pytest.raises(IntegrityError):
            db.session.commit()
        db.session.rollback()


def test_bcv_drop_blocks_operating_rate_until_admin_sets_manual_override(client, app, monkeypatch):
    class FakeResponse:
        text = '<div id="dolar"><div class="view-content">39,0000</div></div>'

        @staticmethod
        def raise_for_status():
            return None

    monkeypatch.setattr("app.services.bcv_service.requests.get", lambda *args, **kwargs: FakeResponse())
    with app.app_context():
        yesterday = ExchangeRate(
            date=business_today() - timedelta(days=1),
            usd_to_ves=Decimal("50.0000"),
            source="bcv_api",
            status="active",
            user_id=None,
            created_at=utc_now(),
            observed_at=utc_now(),
        )
        db.session.add(yesterday)
        db.session.commit()

    login(client, "root")
    blocked = client.post("/api/tasa/sincronizar")
    assert blocked.status_code == 409
    client.post("/salir")
    login(client)
    blocked_sale = client.post("/api/facturas", json={
        "customer": "Cliente de prueba",
        "items": [{"code": "TEST-001", "quantity": "1"}],
        "payments": [{"method": "Efectivo USD", "amount": "10.00"}],
    })
    assert blocked_sale.status_code == 400
    assert "tasa" in blocked_sale.get_json()["error"].lower()
    client.post("/salir")
    login(client, "root")
    manual = client.post("/api/tasa", json={
        "date": business_today().isoformat(),
        "rate": "48.2500",
    })
    assert manual.status_code == 200, manual.get_json()
    with app.test_request_context("/api/tasa"):
        root = db.session.scalar(db.select(User).where(User.username == "root"))
        assert root is not None
        assert current_rate() == Decimal("48.2500")
        drop = db.session.scalar(db.select(ExchangeRate).where(ExchangeRate.status == "blocked_drop"))
        override = db.session.scalar(db.select(ExchangeRate).where(ExchangeRate.source == "manual_override").order_by(ExchangeRate.id.desc()))
        assert drop is not None
        assert override.user_id == root.id


def test_invoice_void_restores_decimal_stock_and_is_audited(client, app):
    login(client)
    created = client.post("/api/facturas", json={
        "customer": "Cliente de prueba",
        "items": [{"code": "TEST-001", "quantity": "2"}],
        "payments": [{"method": "Efectivo USD", "amount": "20.00"}],
    })
    assert created.status_code == 201, created.get_json()
    number = created.get_json()["number"]

    with app.app_context():
        assert db.session.get(Product, "TEST-001").stock == Decimal("3.0000")
    ticket = client.get(created.get_json()["ticket_url"])
    assert ticket.status_code == 200
    assert b"Cliente de prueba" in ticket.data

    cancelled = client.post(f"/api/facturas/{number}/anular", json={"reason": "Venta cancelada"})
    assert cancelled.status_code == 200, cancelled.get_json()
    assert cancelled.get_json()["status"] == "Anulada"
    repeated = client.post(f"/api/facturas/{number}/anular", json={"reason": "Reintento"})
    assert repeated.status_code == 400
    with app.app_context():
        assert db.session.get(Product, "TEST-001").stock == Decimal("5.0000")
        movement = db.session.scalar(db.select(InventoryMovement).where(
            InventoryMovement.reference == number,
            InventoryMovement.kind == "ANULACION",
        ))
        assert movement.quantity == Decimal("2.0000")
        payment = db.session.scalar(
            db.select(InvoicePayment).where(InvoicePayment.invoice_number == number)
        )
        reversal = db.session.scalar(
            db.select(InvoicePaymentReversal).where(
                InvoicePaymentReversal.payment_id == payment.id
            )
        )
        assert payment.validation_status == "VALIDADO"
        assert reversal is not None
        assert reversal.amount == payment.amount
        assert reversal.equivalent_usd == payment.equivalent_usd
        assert reversal.reason == "Venta cancelada"
        assert reversal.created_by is not None
        metrics = financial_metrics(business_today(), business_today())
        assert metrics["sales"] == Decimal("0.00")
        assert db.session.scalar(
            db.select(InvoicePaymentRefund).where(InvoicePaymentRefund.reversal_id == reversal.id)
        ) is None
        assert metrics["collected"] == Decimal("20.00")
        assert metrics["cash_flow"] == Decimal("20.00")
        assert cash_overview()["expected"]["Efectivo USD"] == Decimal("20.00")

    refunded_at = business_now().replace(tzinfo=None, microsecond=0).isoformat(timespec="minutes")
    refund_response = client.post(f"/api/reembolsos/{reversal.id}", json={
        "refunded_at": refunded_at,
        "reference": "REF-TEST-001",
    })
    assert refund_response.status_code == 201, refund_response.get_json()
    duplicate_refund = client.post(f"/api/reembolsos/{reversal.id}", json={
        "refunded_at": refunded_at,
        "reference": "REF-TEST-002",
    })
    assert duplicate_refund.status_code == 400
    with app.app_context():
        refund = db.session.scalar(
            db.select(InvoicePaymentRefund).where(InvoicePaymentRefund.reversal_id == reversal.id)
        )
        assert refund.reference == "REF-TEST-001"
        assert refund.created_by is not None
        metrics = financial_metrics(business_today(), business_today())
        assert metrics["sales"] == Decimal("0.00")
        assert metrics["collected"] == Decimal("0.00")
        assert metrics["cash_flow"] == Decimal("0.00")
        assert cash_overview()["expected"]["Efectivo USD"] == Decimal("0.00")

    today = business_today().isoformat()
    report_page = client.get(f"/reporte?desde={today}&hasta={today}")
    assert b"Reversos y reembolsos" in report_page.data
    assert b"REEMBOLSADO" in report_page.data
    assert b"Venta cancelada" in report_page.data
    assert b"REF-TEST-001" in report_page.data
    exported = client.get(f"/reporte/descargar/xlsx?desde={today}&hasta={today}")
    workbook = load_workbook(BytesIO(exported.data), data_only=True)
    assert workbook["Reversos"]["A2"].value
    assert workbook["Reversos"]["I2"].value == "Venta cancelada"
    assert workbook["Reversos"]["K2"].value == "REEMBOLSADO"
    assert workbook["Reversos"]["M2"].value == "REF-TEST-001"


def test_invoice_partial_payments_mobile_validation_and_call_follow_up(client, app):
    login(client)
    assert client.get("/pagos/seguimiento").status_code == 200
    created = client.post("/api/facturas", json={
        "customer": "Cliente con saldo",
        "customer_phone": "04121234567",
        "payment_due_date": "2026-12-10",
        "items": [{"code": "TEST-001", "quantity": "1"}],
        "payments": [{"method": "Efectivo USD", "amount": "3.00"}],
    })
    assert created.status_code == 201, created.get_json()
    number = created.get_json()["number"]
    assert number.startswith("CP-")

    with app.app_context():
        invoice = db.session.get(Invoice, number)
        assert invoice.customer_phone == "04121234567"
        assert invoice.total == Decimal("10.00")
        assert invoice.payment_due_date.isoformat() == "2026-12-10"
        assert invoice.payments[0].validation_status == "VALIDADO"
        assert invoice.payments[0].paid_at is not None

    added = client.post(f"/api/facturas/{number}/pagos", json={
        "method": "Pago Móvil",
        "amount": "80",
        "reference": "123456789",
    })
    assert added.status_code == 201, added.get_json()
    assert added.get_json()["validation_status"] == "POR_VALIDAR"
    assert added.get_json()["invoice"]["paid_total"] == "3.00"
    assert added.get_json()["invoice"]["balance"] == "7.00"

    queue = client.get("/api/facturas/seguimiento-pagos")
    assert queue.status_code == 200
    assert len(queue.get_json()["payments"]) == 1
    payment_id = queue.get_json()["payments"][0]["id"]
    validated = client.post(f"/api/pagos/{payment_id}/validar", json={"accepted": True})
    assert validated.status_code == 200, validated.get_json()
    assert validated.get_json()["call_pending"] is True
    assert validated.get_json()["paid_total"] == "5.00"
    assert validated.get_json()["payment_status"] == "PARCIAL"

    called = client.post(f"/api/facturas/{number}/llamada", json={})
    assert called.status_code == 200
    assert called.get_json()["call_pending"] is False
    assert called.get_json()["called_at"]

    final_payment = client.post(f"/api/facturas/{number}/pagos", json={
        "method": "Efectivo USD",
        "amount": "5.00",
    })
    assert final_payment.status_code == 201, final_payment.get_json()
    assert final_payment.get_json()["invoice"]["payment_status"] == "PAGADA"
    assert final_payment.get_json()["invoice"]["balance"] == "0.00"
    ticket = client.get(created.get_json()["ticket_url"])
    assert ticket.status_code == 200
    assert b"COMPROBANTE DE PAGO" in ticket.data
    assert b"V-12345678" not in ticket.data
    assert b"Abonado validado" in ticket.data


def test_partial_payment_installments_are_listed_individually_in_reports(client):
    login(client)
    created = client.post("/api/facturas", json={
        "customer": "Cliente con abonos",
        "items": [{"code": "TEST-001", "quantity": "2"}],
        "payments": [{"method": "Efectivo USD", "amount": "10.00"}],
    })
    assert created.status_code == 201, created.get_json()
    invoice_number = created.get_json()["number"]
    ticket = client.get(created.get_json()["ticket_url"])
    assert ticket.status_code == 200
    assert b"COMPROBANTE DE PAGO" in ticket.data
    assert b"PARCIAL" in ticket.data

    added = client.post(f"/api/facturas/{invoice_number}/pagos", json={
        "method": "Efectivo USD",
        "amount": "5.00",
    })
    assert added.status_code == 201, added.get_json()
    assert added.get_json()["invoice"]["payment_status"] == "PARCIAL"

    today = business_today().isoformat()
    report = client.get(f"/reporte?desde={today}&hasta={today}")
    assert report.status_code == 200
    assert report.data.count(invoice_number.encode()) >= 3
    assert b"Abonos y pagos recibidos" in report.data
    assert b"10.00 USD" in report.data
    assert b"5.00 USD" in report.data
    assert b"2 pagos individuales registrados" in report.data

    printed = client.get(f"/reporte/impresion?desde={today}&hasta={today}")
    assert printed.status_code == 200
    assert b"Abonos y pagos recibidos" in printed.data
    assert b"10.00 USD" in printed.data
    assert b"5.00 USD" in printed.data

    spreadsheet = client.get(f"/reporte/descargar/xlsx?desde={today}&hasta={today}")
    workbook = load_workbook(BytesIO(spreadsheet.data), data_only=True)
    assert "Abonos" in workbook.sheetnames
    payments = workbook["Abonos"]
    assert payments.max_row == 3
    assert [payments.cell(row, 6).value for row in (2, 3)] == [10, 5]
    assert [payments.cell(row, 2).value for row in (2, 3)] == [invoice_number, invoice_number]


def test_invoice_can_be_created_with_initial_mobile_payment(client, app):
    login(client)
    created = client.post("/api/facturas", json={
        "customer": "Cliente Pago Móvil",
        "customer_phone": "04121234567",
        "items": [{"code": "TEST-001", "quantity": "1"}],
        "payments": [{
            "method": "Pago Móvil",
            "amount": "80",
            "reference": "123456789",
        }],
    })

    assert created.status_code == 201, created.get_json()
    with app.app_context():
        invoice = db.session.get(Invoice, created.get_json()["number"])
        assert invoice.payments[0].validation_status == "POR_VALIDAR"


def test_expenses_page_switches_between_operating_expenses_and_shrinkages(client):
    login(client)
    expense = client.post("/api/egresos", json={
        "concept": "Servicio eléctrico",
        "category": "Servicios",
        "amount": "5.25",
        "method": "Efectivo USD",
    })
    assert expense.status_code == 201, expense.get_json()

    shrinkage = client.post("/api/mermas", json={
        "code": "TEST-001",
        "quantity": "1",
        "reason": "Producto dañado",
    })
    assert shrinkage.status_code == 200, shrinkage.get_json()

    page = client.get("/gastos")
    assert page.status_code == 200
    assert page.data.count(b"<table") == 1
    assert b'data-expenses-view="expenses"' in page.data
    assert b'data-expenses-view="shrinkages"' in page.data

    data = client.get("/api/egresos")
    assert data.status_code == 200
    result = data.get_json()
    assert any(item["concept"] == "Servicio eléctrico" for item in result["expenses"])
    assert any(item["reason"] == "Producto dañado" for item in result["shrinkages"])
    assert result["shrinkages"][0]["user"] == "Admin Test"


def test_payment_method_migration_repairs_legacy_utf8_enum(app):
    payment_method_enum = (
        "ENUM('Efectivo USD', 'Efectivo Bs', 'Pago MÃ³vil', "
        "'Transferencia', 'Punto de Venta') NOT NULL"
    )
    with app.app_context(), db.engine.begin() as connection:
        connection.execute(db.text(
            f"ALTER TABLE factura_pagos MODIFY COLUMN metodo {payment_method_enum}"
        ))
        migration_008(connection)
        column_types = connection.execute(db.text("""
            SELECT COLUMN_TYPE
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND DATA_TYPE = 'enum'
              AND COLUMN_NAME IN ('metodo', 'metodo_pago')
              AND TABLE_NAME IN ('factura_pagos', 'compras', 'egresos', 'cierre_caja_conteos')
        """)).scalars().all()

    assert len(column_types) == 4
    assert all("Pago Móvil" in column_type for column_type in column_types)
    assert all("Pago MÃ³vil" not in column_type for column_type in column_types)


def test_equipment_loans_use_independent_inventory_and_release_on_return(client, app):
    login(client)
    assert client.get("/prestamos").status_code == 200
    with app.app_context():
        root_id = db.session.scalar(db.select(User.id).where(User.username == "root"))
    missing_equipment = client.post("/api/prestamos", json={
        "equipment_id": 999999,
        "recipient_name": "Persona Receptora",
        "recipient_identity": "V-12345678",
        "recipient_contact": "04121234567",
    })
    assert missing_equipment.status_code == 404

    equipment_response = client.post("/api/equipos-prestables", json={
        "code": "EQ-001",
        "name": "Proyector",
        "manufacturer": "Epson",
        "type": "Periféricos/Componentes",
        "model": "EB-X05",
        "serial_number": "SN-001",
        "serial_uc": "UC-001",
        "inventory_number": "INV-001",
        "state": "Bueno",
        "location": "Oficina Principal",
        "alternate_user": "Usuario alternativo",
        "quantity_reference": "1 unidad",
        "technical_description": "HDMI, 3500 lm",
        "condition_notes": "Buen estado",
    })
    assert equipment_response.status_code == 201, equipment_response.get_json()
    equipment_id = equipment_response.get_json()["id"]
    loan_page = client.get("/prestamos")
    assert b'id="loan-equipment-code"' in loan_page.data
    assert b'id="available-equipment-codes"' in loan_page.data
    assert loan_page.data.count(b"<table") == 1
    assert b"data-equipment-view=\"history\"" in loan_page.data
    inventory_response = client.get("/api/prestamos/inventario")
    assert inventory_response.status_code == 200
    assert any(item["code"] == "EQ-001" for item in inventory_response.get_json()["available_equipment"])

    loan_response = client.post("/api/prestamos", json={
        "equipment_id": equipment_id,
        "recipient_name": "Persona Receptora",
        "recipient_identity": "V-12345678",
        "recipient_contact": "04121234567",
        "delivered_by_id": root_id,
        "expected_return_date": "2026-12-20",
        "condition_at_delivery": "Sin daños visibles",
        "delivery_location": "Departamento de Ciencias",
        "observations": "Incluye cable de poder",
    })
    assert loan_response.status_code == 201, loan_response.get_json()
    loan_id = loan_response.get_json()["id"]
    assert loan_response.get_json()["delivered_by"] == "Admin Test"
    certificate = client.get(f"/prestamos/{loan_id}/constancia")
    assert certificate.status_code == 200
    assert b"CONSTANCIA DE PR\xc3\x89STAMO DE EQUIPO" in certificate.data
    assert b"COMPROBANTE DE VENTA" not in certificate.data
    assert b"Departamento de Ciencias" in certificate.data
    assert certificate.data.count(b'class="signature-space"') == 2
    assert b"Firma presencial de quien entrega" in certificate.data
    assert b"Firma presencial de quien recibe" in certificate.data
    assert b"Epson" in certificate.data
    assert b"EB-X05" in certificate.data
    assert b"UC-001" in certificate.data
    assert b"INV-001" in certificate.data
    assert b"Firma digital" not in certificate.data
    assert b"loan-signature-canvas" not in certificate.data

    removed_signature_api = client.post(f"/api/prestamos/{loan_id}/firmas", json={})
    assert removed_signature_api.status_code == 404
    with app.app_context():
        loan = db.session.get(EquipmentLoan, loan_id)
        loan.recipient_signature = "legacy-digital-signature"
        db.session.commit()
    certificate = client.get(f"/prestamos/{loan_id}/constancia")
    assert b"legacy-digital-signature" not in certificate.data

    unavailable = client.post("/api/prestamos", json={
        "equipment_id": equipment_id,
        "recipient_name": "Otra Persona",
        "recipient_identity": "V-87654321",
        "recipient_contact": "Ext. 22",
    })
    assert unavailable.status_code == 400

    returned = client.post(f"/api/prestamos/{loan_id}/devolucion", json={
        "condition_at_return": "Devuelto completo",
    })
    assert returned.status_code == 200, returned.get_json()
    assert returned.get_json()["status"] == "DEVUELTO"
    with app.app_context():
        equipment = db.session.get(LoanableEquipment, equipment_id)
        loan = db.session.get(EquipmentLoan, loan_id)
        assert equipment.availability == "DISPONIBLE"
        assert loan.returned_at is not None
        assert db.session.get(Product, "TEST-001").stock == Decimal("5.0000")


def test_equipment_catalog_filters_csv_preview_and_status_report(client):
    login(client)
    created = client.post("/api/equipos-prestables", json={
        "code": "EQ-FILTER-001",
        "name": "CPU de prueba",
        "manufacturer": "Dell",
        "type": "CPU/Desktop",
        "model": "OptiPlex",
        "serial_number": "SER-100",
        "serial_uc": "UC-100",
        "inventory_number": "INV-100",
        "state": "Dañado",
        "location": "Almacén de Administración",
    })
    assert created.status_code == 201

    filtered = client.get("/prestamos", query_string={
        "estado": "Dañado",
        "disponibilidad": "DISPONIBLE",
        "lugar": "Almacén de Administración",
        "q": "UC-100",
    })
    assert filtered.status_code == 200
    assert b'value="Da\xc3\xb1ado" selected' in filtered.data
    filtered_data = client.get("/api/prestamos/inventario", query_string={
        "estado": "Dañado",
        "disponibilidad": "DISPONIBLE",
        "lugar": "Almacén de Administración",
        "q": "UC-100",
    })
    assert filtered_data.status_code == 200
    assert [item["name"] for item in filtered_data.get_json()["equipment"]] == ["CPU de prueba"]

    csv_text = (
        "codigo,nombre,fabricante,tipo,modelo,numero_serie,serial_uc,"
        "numero_inventario,estado,lugar,observaciones\n"
        "EQ-CSV-001,Impresora CSV,HP,Impresora,HP-01,SER-200,"
        "UC-200,INV-200,Bueno,Oficina Principal,CSV validado\n"
    )
    preview = client.post(
        "/prestamos/importar-csv",
        data={"file": (BytesIO(csv_text.encode("utf-8")), "equipos.csv")},
        content_type="multipart/form-data",
    )
    assert preview.status_code == 200
    assert b"EQ-CSV-001" in preview.data
    assert b'name="state_2"' in preview.data


def test_password_recovery_sends_reset_link_out_of_band(client, app, monkeypatch):
    authenticated_client = app.test_client()
    login(authenticated_client)
    sent_messages = []
    app.config["PUBLIC_BASE_URL"] = "https://fundaprofaces.example.test"
    monkeypatch.setattr(
        "app.blueprints.auth.send_password_reset_email",
        lambda recipient, token: sent_messages.append((
            recipient,
            f"{app.config['PUBLIC_BASE_URL']}/restablecer/{token}",
        )),
    )

    known_account = client.post("/recuperar", data={"identifier": "admin@example.test"})
    unknown_account = client.post("/recuperar", data={"identifier": "missing@example.test"})

    assert known_account.status_code == unknown_account.status_code == 200
    generic_message = "Si la cuenta existe y está activa, se enviarán instrucciones".encode("utf-8")
    assert generic_message in known_account.data
    assert generic_message in unknown_account.data
    assert b"modo desarrollo" not in known_account.data
    assert len(sent_messages) == 1
    recipient, reset_url = sent_messages[0]
    assert recipient == "admin@example.test"
    token = reset_url.rsplit("/", 1)[-1]
    assert token.encode() not in known_account.data

    reset_path = reset_url.replace(app.config["PUBLIC_BASE_URL"], "")
    assert client.get(reset_path).status_code == 200
    reset_response = client.post(reset_path, data={
        "password": "new-test-password",
        "confirmation": "new-test-password",
    })
    assert reset_response.status_code == 302
    with app.app_context():
        user = db.session.scalar(db.select(User).where(User.username == "admin"))
        reset_token = db.session.scalar(
            db.select(PasswordResetToken).where(
                PasswordResetToken.token_hash == hash_password_reset_token(token)
            )
        )
        assert check_password_hash(user.password_hash, "new-test-password")
        assert reset_token.used is True
        sessions = db.session.scalars(
            db.select(ServerSessionRecord).where(ServerSessionRecord.user_id == user.id)
        ).all()
        assert sessions == []
    assert authenticated_client.get("/dashboard").status_code == 302


def test_password_reset_email_requires_starttls(app, monkeypatch):
    sent_messages = []
    starttls_calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("smtp.example.test", 587, 10)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ehlo(self):
            return None

        def starttls(self, context):
            starttls_calls.append(context)

        def send_message(self, message):
            sent_messages.append(message)

    app.config.update({
        "PUBLIC_BASE_URL": "https://fundaprofaces.example.test",
        "SMTP_HOST": "smtp.example.test",
        "SMTP_PORT": 587,
        "SMTP_FROM": "noreply@example.test",
    })
    monkeypatch.setattr("app.services.email.smtplib.SMTP", FakeSMTP)

    with app.test_request_context("/"):
        from app.services.email import send_password_reset_email
        send_password_reset_email("admin@example.test", "one-time-token")

    assert len(starttls_calls) == 1
    assert sent_messages[0]["To"] == "admin@example.test"
    assert "one-time-token" in sent_messages[0].get_content()


def test_password_recovery_invalidates_token_when_email_cannot_be_sent(client, app, monkeypatch):
    sent_tokens = []

    def fail_delivery(_recipient, token):
        sent_tokens.append(token)
        raise EmailDeliveryError("SMTP no disponible")

    app.config["PUBLIC_BASE_URL"] = "https://fundaprofaces.example.test"
    monkeypatch.setattr("app.blueprints.auth.send_password_reset_email", fail_delivery)

    response = client.post("/recuperar", data={"identifier": "admin@example.test"})

    assert response.status_code == 200
    with app.app_context():
        admin_id = db.session.scalar(db.select(User.id).where(User.username == "admin"))
        reset_token = db.session.scalar(
            db.select(PasswordResetToken).where(PasswordResetToken.user_id == admin_id)
        )
        assert reset_token is not None
        assert reset_token.used is True
        assert reset_token.token_hash == hash_password_reset_token(sent_tokens[0])
        assert sent_tokens[0].encode() not in response.data


def test_products_are_persisted_and_root_write_routes_are_forbidden(client):
    login(client)
    response = client.post("/api/productos", json={
        "code": "TEST-002",
        "name": "Segundo producto",
        "category": "Prueba",
        "cost": "1.2500",
        "price": "3.50",
        "stock": "0",
        "minimum": "0",
    })
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["price"] == "3.50"
    assert client.post("/salir").status_code == 302
    login(client, "root")
    with client.session_transaction() as browser_session:
        assert browser_session["role"] == "root"
    forbidden = client.post("/api/productos", json={
        "code": "ROOT-001",
        "name": "Producto no autorizado",
        "category": "Prueba",
        "cost": "1.0000",
        "price": "2.00",
        "stock": "0",
        "minimum": "0",
    })
    assert forbidden.status_code == 403


def test_presentation_formula_price_uses_decimal_and_integer_factor(client):
    login(client)
    response = client.post("/api/productos/TEST-001/presentaciones", json={
        "name": "Resma 500",
        "conversion_factor": 500,
        "cost_usd": "1.25",
        "pricing_mode": "formula",
        "margin_percent": "20.00",
    })
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["price_usd"] == "1.50"
    assert response.get_json()["price_ves_snapshot"] == "60.00"

    invalid_factor = client.post("/api/productos/TEST-001/presentaciones", json={
        "name": "Paquete decimal",
        "conversion_factor": "12.5",
        "cost_usd": "1.25",
        "pricing_mode": "formula",
        "margin_percent": "20.00",
    })
    assert invalid_factor.status_code == 400


def test_report_downloads_are_valid_files(client):
    login(client)
    today = business_today().isoformat()
    printed = client.get(f"/reporte/impresion?desde={today}&hasta={today}")
    assert printed.status_code == 200
    assert b"images/logo-fundaprofaces.png" in printed.data

    pdf = client.get(f"/reporte/descargar/pdf?desde={today}&hasta={today}")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data.startswith(b"%PDF")
    assert b"/Subtype /Image" in pdf.data

    spreadsheet = client.get(f"/reporte/descargar/xlsx?desde={today}&hasta={today}")
    assert spreadsheet.status_code == 200
    with ZipFile(BytesIO(spreadsheet.data)) as archive:
        assert "xl/media/image1.png" in archive.namelist()
        assert "xl/drawings/drawing1.xml" in archive.namelist()
    workbook = load_workbook(BytesIO(spreadsheet.data), data_only=True)
    assert {"Resumen", "Comprobantes", "Compras", "Kardex", "Tasas BCV"} <= set(workbook.sheetnames)
    assert workbook["Resumen"]["B5"].value == 0


def test_equipment_movement_report_preview_and_downloads(client):
    login(client)
    today = business_today().isoformat()
    equipment = client.post("/api/equipos-prestables", json={
        "code": "REPORT-EQ-001",
        "name": "Equipo para reporte",
        "condition_notes": "Operativo",
    })
    assert equipment.status_code == 201, equipment.get_json()
    loan = client.post("/api/prestamos", json={
        "equipment_id": equipment.get_json()["id"],
        "recipient_name": "Persona Receptora",
        "recipient_identity": "V-12345678",
        "recipient_contact": "Departamento de prueba",
        "condition_at_delivery": "Buen estado",
    })
    assert loan.status_code == 201, loan.get_json()
    returned = client.post(f"/api/prestamos/{loan.get_json()['id']}/devolucion", json={
        "condition_at_return": "Devuelto completo",
    })
    assert returned.status_code == 200, returned.get_json()

    preview = client.get(f"/reporte?desde={today}&hasta={today}&tipo=equipos")
    assert preview.status_code == 200
    assert b"Vista previa" in preview.data
    assert b"SALIDA" in preview.data
    assert b"ENTRADA" in preview.data
    assert b"REPORT-EQ-001" in preview.data

    printed = client.get(f"/reporte/impresion?desde={today}&hasta={today}&tipo=equipos")
    assert printed.status_code == 200
    assert b"Movimientos de equipos prestables" in printed.data
    assert b"REPORT-EQ-001" in printed.data

    pdf = client.get(f"/reporte/descargar/pdf?desde={today}&hasta={today}&tipo=equipos")
    assert pdf.status_code == 200
    assert pdf.mimetype == "application/pdf"
    assert pdf.data.startswith(b"%PDF")

    spreadsheet = client.get(f"/reporte/descargar/xlsx?desde={today}&hasta={today}&tipo=equipos")
    assert spreadsheet.status_code == 200
    workbook = load_workbook(BytesIO(spreadsheet.data), data_only=True)
    assert {"Movimientos equipos", "Resumen"} <= set(workbook.sheetnames)
    movement_sheet = workbook["Movimientos equipos"]
    assert movement_sheet.max_row == 3
    assert movement_sheet["B2"].value == "SALIDA · PRÉSTAMO"
    assert movement_sheet["B3"].value == "ENTRADA · DEVOLUCIÓN"
    assert movement_sheet["D2"].value == "REPORT-EQ-001"


def test_excel_preview_and_confirm_are_atomic(client, app):
    login(client)
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["code", "name", "stock", "minimum", "cost", "price", "category", "unit", "barcode"])
    sheet.append(["XL-001", "Producto Excel", 12, 2, 1.25, 2.50, "General", "unidad", "exento", 0, "ABC123"])
    sheet.append(["XL-002", "Producto inválido", 12.5, 2, 1.25, 2.50, "General", "unidad", "exento", 0, "ABC124"])
    stream = BytesIO()
    workbook.save(stream)
    stream.seek(0)

    preview = client.post("/api/importaciones/preview", data={"file": (stream, "inventario.xlsx")}, content_type="multipart/form-data")
    assert preview.status_code == 201
    body = preview.get_json()
    assert body["status"] == "preview"
    assert any(not row["is_valid"] for row in body["rows"])

    batch_id = body["id"]
    rejected = client.post(f"/api/importaciones/{batch_id}/confirmar")
    assert rejected.status_code == 400
    with app.app_context():
        assert db.session.get(Product, "XL-001") is None


def test_barcode_is_global_and_presentation_must_belong_to_product(client):
    login(client)
    presentation = client.post("/api/productos/TEST-001/presentaciones", json={
        "name": "Caja 10",
        "conversion_factor": 10,
        "cost_usd": "1.00",
        "pricing_mode": "manual",
        "price_usd": "2.00",
    })
    assert presentation.status_code == 201
    presentation_id = presentation.get_json()["id"]

    first = client.post("/api/productos/TEST-001/codigos-barras", json={
        "barcode": "BARCODE001",
        "presentation_id": presentation_id,
    })
    assert first.status_code == 201
    second = client.post("/api/productos/TEST-001/codigos-barras", json={"barcode": "BARCODE001"})
    assert second.status_code == 400
