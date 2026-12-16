from datetime import datetime
from decimal import Decimal

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlalchemy.dialects.mysql import BIGINT, JSON, MEDIUMTEXT

db = SQLAlchemy()

PERMISSION_KEYS = ("facturacion", "productos", "prestamos", "compras", "egresos", "caja", "reportes")
PAYMENT_METHODS = ("Efectivo USD", "Efectivo Bs", "Pago Móvil", "Transferencia", "Punto de Venta")


class User(db.Model):
    __tablename__ = "usuarios"
    __table_args__ = (Index("ix_user_deleted_active", "is_deleted", "is_active"),)

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    username = db.Column(db.String(80), nullable=False, unique=True)
    email = db.Column(db.String(254), nullable=False, unique=True)
    full_name = db.Column(db.String(150), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.Enum("root", "admin"), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    must_change_password = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    session_version = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    is_deleted = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    deleted_at = db.Column(db.DateTime)
    deleted_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    permissions = db.relationship("AdminPermission", cascade="all, delete-orphan", lazy="selectin")
    deleted_by_user = db.relationship("User", remote_side=[id], foreign_keys=[deleted_by])

    def can(self, permission):
        return self.role == "root" or permission in {item.permission for item in self.permissions}


class AdminPermission(db.Model):
    __tablename__ = "usuarios_permisos"
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="CASCADE"), primary_key=True)
    permission = db.Column(db.Enum(*PERMISSION_KEYS), primary_key=True)


class Product(db.Model):
    __tablename__ = "productos"
    __table_args__ = (
        CheckConstraint("stock >= 0", name="ck_product_stock_nonnegative"),
        CheckConstraint("stock_min >= 0", name="ck_product_min_nonnegative"),
        CheckConstraint("stock_base_units >= 0", name="ck_product_stock_base_nonnegative"),
        CheckConstraint("stock = stock_base_units", name="ck_product_stock_base_sync"),
        CheckConstraint("minimum_base_units >= 1", name="ck_product_minimum_base_positive"),
        Index("ix_product_name_active", "nombre", "activo"),
    )

    code = db.Column(db.String(40), primary_key=True)
    barcode = db.Column(db.String(60), nullable=True, index=True)
    name = db.Column("nombre", db.String(120), nullable=False)
    category = db.Column("categoria", db.String(60), nullable=False, default="General")
    unit = db.Column("unidad", db.String(20), nullable=False, default="unidad")
    stock = db.Column(db.Numeric(14, 4), nullable=False, default=Decimal("0"))
    minimum = db.Column("stock_min", db.Numeric(14, 4), nullable=False, default=Decimal("0"))
    base_unit_name = db.Column(db.String(30), nullable=False, default="unidad", server_default="unidad")
    stock_base_units = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    minimum_base_units = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    cost = db.Column("costo", db.Numeric(14, 4), nullable=False, default=Decimal("0"))
    price = db.Column("precio", db.Numeric(12, 2), nullable=False)
    active = db.Column("activo", db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    presentations = db.relationship("ProductPresentation", back_populates="product")


class ExchangeRate(db.Model):
    __tablename__ = "exchange_rates"
    __table_args__ = (
        CheckConstraint("usd_to_ves > 0", name="ck_exchange_rate_positive"),
        Index("ix_exchange_rate_date_created", "rate_date", "created_at"),
        Index("ix_exchange_rate_status_date", "status", "rate_date"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    date = db.Column("rate_date", db.Date, nullable=False)
    usd_to_ves = db.Column(db.Numeric(14, 4), nullable=False)
    source = db.Column(db.Enum("bcv_api", "manual_override"), nullable=False)
    status = db.Column(db.Enum("active", "blocked_drop"), nullable=False, default="active", server_default="active")
    user_id = db.Column("authorized_by", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="RESTRICT"))
    observed_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    creator = db.relationship("User")


class Supplier(db.Model):
    __tablename__ = "proveedores"
    __table_args__ = (Index("ix_supplier_active_name", "is_active", "name"),)

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(254))
    phone = db.Column(db.String(50))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    products = db.relationship("SupplierProduct", back_populates="supplier")


class SupplierProduct(db.Model):
    __tablename__ = "productos_proveedor"
    __table_args__ = (
        UniqueConstraint("supplier_id", "supplier_code", name="uq_supplier_product_code"),
        CheckConstraint(
            "supplier_code = UPPER(TRIM(supplier_code)) AND supplier_code NOT REGEXP '[^A-Z0-9._/-]'",
            name="ck_supplier_code_normalized",
        ),
        Index("ix_supplier_product_product", "product_code"),
    )

    supplier_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("proveedores.id", ondelete="RESTRICT", onupdate="CASCADE"), primary_key=True)
    product_code = db.Column(db.String(40), db.ForeignKey("productos.code", ondelete="RESTRICT", onupdate="CASCADE"), primary_key=True)
    supplier_code = db.Column(db.String(80), nullable=False)
    supplier = db.relationship("Supplier", back_populates="products")
    product = db.relationship("Product")


class ProductPresentation(db.Model):
    __tablename__ = "product_presentations"
    __table_args__ = (
        UniqueConstraint("product_code", "name", name="uq_presentation_product_name"),
        UniqueConstraint("product_code", "conversion_factor", name="uq_presentation_product_factor"),
        UniqueConstraint("id", "product_code", name="uq_presentation_id_product"),
        CheckConstraint("conversion_factor >= 1", name="ck_presentation_factor_positive"),
        CheckConstraint("cost_usd >= 0", name="ck_presentation_cost_nonnegative"),
        CheckConstraint("price_usd IS NULL OR price_usd >= 0", name="ck_presentation_price_nonnegative"),
        CheckConstraint("price_ves_snapshot IS NULL OR price_ves_snapshot >= 0", name="ck_presentation_ves_nonnegative"),
        CheckConstraint(
            "(pricing_mode = 'manual' AND price_usd IS NOT NULL AND margin_percent IS NULL) OR "
            "(pricing_mode = 'formula' AND price_usd IS NOT NULL AND margin_percent IS NOT NULL AND margin_percent >= 0)",
            name="ck_presentation_pricing_configuration",
        ),
        Index("ix_presentation_product", "product_code"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    product_code = db.Column(db.String(40), db.ForeignKey("productos.code", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(80), nullable=False)
    conversion_factor = db.Column(db.Integer, nullable=False)
    cost_usd = db.Column(db.Numeric(14, 4), nullable=False)
    pricing_mode = db.Column(db.Enum("manual", "formula"), nullable=False)
    margin_percent = db.Column(db.Numeric(5, 2))
    price_usd = db.Column(db.Numeric(12, 2))
    price_ves_snapshot = db.Column(db.Numeric(12, 2))
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    product = db.relationship("Product", back_populates="presentations")


class ProductBarcode(db.Model):
    __tablename__ = "product_barcodes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["presentation_id", "product_code"],
            ["product_presentations.id", "product_presentations.product_code"],
            name="fk_barcode_presentation_product",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        CheckConstraint("barcode REGEXP '^[A-Za-z0-9]+$'", name="ck_barcode_standard"),
        Index("ix_product_barcode_product", "product_code"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    barcode = db.Column(db.String(80), nullable=False, unique=True)
    product_code = db.Column(db.String(40), db.ForeignKey("productos.code", ondelete="RESTRICT", onupdate="CASCADE"), nullable=False)
    presentation_id = db.Column(BIGINT(unsigned=True))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    presentation = db.relationship("ProductPresentation")


class InventoryMovement(db.Model):
    __tablename__ = "movimientos_inventario"

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    product_code = db.Column("producto_codigo", db.String(40), db.ForeignKey("productos.code", ondelete="RESTRICT"), nullable=False)
    kind = db.Column("tipo", db.Enum("APERTURA", "COMPRA", "VENTA", "MERMA", "AJUSTE", "ANULACION", "DESGLOSE"), nullable=False)
    quantity = db.Column("cantidad", db.Numeric(14, 4), nullable=False)
    unit_cost = db.Column("costo_unitario", db.Numeric(14, 4), nullable=False)
    reference = db.Column("referencia", db.String(60), nullable=False)
    note = db.Column("motivo", db.String(300), nullable=False, default="")
    occurred_at = db.Column("ocurrido_en", db.DateTime, nullable=False, default=datetime.utcnow)
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    presentation_id = db.Column(BIGINT(unsigned=True))
    presentation_quantity = db.Column(db.Integer)
    base_unit_delta = db.Column(db.Integer)
    exchange_rate_snapshot = db.Column(db.Numeric(14, 4))
    amount_usd_snapshot = db.Column(db.Numeric(12, 2))
    amount_ves_snapshot = db.Column(db.Numeric(12, 2))
    __table_args__ = (
        CheckConstraint("cantidad <> 0", name="ck_inventory_movement_nonzero"),
        CheckConstraint("presentation_quantity IS NULL OR presentation_quantity > 0", name="ck_movement_presentation_quantity_positive"),
        CheckConstraint("exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0", name="ck_movement_rate_positive"),
        CheckConstraint("amount_usd_snapshot IS NULL OR amount_usd_snapshot >= 0", name="ck_movement_usd_nonnegative"),
        CheckConstraint("amount_ves_snapshot IS NULL OR amount_ves_snapshot >= 0", name="ck_movement_ves_nonnegative"),
        ForeignKeyConstraint(
            ["presentation_id", "producto_codigo"],
            ["product_presentations.id", "product_presentations.product_code"],
            name="fk_movement_presentation_product",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        Index("ix_inventory_product_date", "producto_codigo", "ocurrido_en", "id"),
        Index("ix_inventory_presentation_date", "presentation_id", "ocurrido_en"),
    )
    product = db.relationship("Product")
    user = db.relationship("User")
    presentation = db.relationship("ProductPresentation", overlaps="product")


class ImportBatch(db.Model):
    __tablename__ = "import_batches"
    __table_args__ = (Index("ix_import_batch_status_created", "status", "created_at"),)

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    filename = db.Column(db.String(255), nullable=False)
    status = db.Column(db.Enum("preview", "ready", "applied", "failed"), nullable=False, default="preview")
    created_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    applied_at = db.Column(db.DateTime)
    rows = db.relationship("ImportBatchRow", back_populates="batch", cascade="all, delete-orphan")


class ImportBatchRow(db.Model):
    __tablename__ = "import_batch_rows"
    __table_args__ = (
        UniqueConstraint("batch_id", "row_number", name="uq_import_batch_row_number"),
        Index("ix_import_batch_row_valid", "batch_id", "is_valid"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    batch_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("import_batches.id", ondelete="CASCADE"), nullable=False)
    row_number = db.Column(db.Integer, nullable=False)
    source_data = db.Column(JSON, nullable=False)
    errors = db.Column(JSON, nullable=False, default=list)
    is_valid = db.Column(db.Boolean, nullable=False, default=False)
    batch = db.relationship("ImportBatch", back_populates="rows")

class Invoice(db.Model):
    __tablename__ = "facturas"
    __table_args__ = (
        CheckConstraint("total_usd >= 0", name="ck_invoice_total_nonnegative"),
        Index("ix_invoice_issue_status", "emitida_en", "estado"),
    )

    number = db.Column("numero", db.String(30), primary_key=True)
    issued_at = db.Column("emitida_en", db.DateTime, nullable=False, default=datetime.utcnow)
    customer = db.Column("cliente", db.String(150), nullable=False, default="Consumidor final")
    customer_phone = db.Column("telefono_cliente", db.String(50), nullable=False, default="")
    payment_due_date = db.Column("fecha_limite_pago", db.Date)
    subtotal = db.Column("subtotal_usd", db.Numeric(12, 2), nullable=False)
    discount = db.Column("descuento_usd", db.Numeric(12, 2), nullable=False, default=Decimal("0"))
    total = db.Column("total_usd", db.Numeric(12, 2), nullable=False)
    total_bs = db.Column("total_bs", db.Numeric(14, 2), nullable=False)
    rate = db.Column("tasa_usd_bs", db.Numeric(14, 4), nullable=False)
    status = db.Column("estado", db.Enum("EMITIDA", "ANULADA"), nullable=False, default="EMITIDA")
    void_reason = db.Column("motivo_anulacion", db.String(300))
    voided_at = db.Column("anulada_en", db.DateTime)
    call_pending = db.Column("llamada_pendiente", db.Boolean, nullable=False, default=False, server_default=db.false())
    called_at = db.Column("llamada_realizada_en", db.DateTime)
    created_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    voided_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    called_by = db.Column("llamada_realizada_por", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    items = db.relationship("InvoiceItem", cascade="all, delete-orphan", lazy="selectin")
    payments = db.relationship("InvoicePayment", back_populates="invoice", cascade="all, delete-orphan", lazy="selectin")
    payment_reversals = db.relationship("InvoicePaymentReversal", back_populates="invoice", lazy="selectin")
    creator = db.relationship("User", foreign_keys=[created_by])
    voider = db.relationship("User", foreign_keys=[voided_by])
    call_recorder = db.relationship("User", foreign_keys=[called_by])


class InvoiceItem(db.Model):
    __tablename__ = "factura_items"
    __table_args__ = (
        CheckConstraint("cantidad > 0", name="ck_invoice_item_quantity"),
        CheckConstraint("presentation_quantity IS NULL OR presentation_quantity > 0", name="ck_invoice_item_presentation_quantity"),
        CheckConstraint("exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0", name="ck_invoice_item_rate_positive"),
        ForeignKeyConstraint(
            ["presentation_id", "producto_codigo"],
            ["product_presentations.id", "product_presentations.product_code"],
            name="fk_invoice_item_presentation_product",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        Index("ix_invoice_items_presentation", "presentation_id", "producto_codigo"),
    )
    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    invoice_number = db.Column("factura_numero", db.String(30), db.ForeignKey("facturas.numero", ondelete="CASCADE"), nullable=False)
    product_code = db.Column("producto_codigo", db.String(40), db.ForeignKey("productos.code", ondelete="RESTRICT"), nullable=False)
    product_name = db.Column("producto_nombre", db.String(120), nullable=False)
    quantity = db.Column("cantidad", db.Numeric(14, 4), nullable=False)
    unit_price = db.Column("precio_unitario", db.Numeric(14, 4), nullable=False)
    unit_cost = db.Column("costo_unitario", db.Numeric(14, 4), nullable=False)
    line_total = db.Column("subtotal_usd", db.Numeric(12, 2), nullable=False)
    presentation_id = db.Column(BIGINT(unsigned=True))
    presentation_quantity = db.Column(db.Integer)
    base_unit_delta = db.Column(db.Integer)
    exchange_rate_snapshot = db.Column(db.Numeric(14, 4))
    presentation = db.relationship("ProductPresentation")


class InvoicePayment(db.Model):
    __tablename__ = "factura_pagos"
    __table_args__ = (
        CheckConstraint("equivalente_usd >= 0", name="ck_payment_equiv_nonnegative"),
        CheckConstraint("monto > 0", name="ck_invoice_payment_amount_positive"),
        Index("ix_invoice_payment_status_date", "estado_validacion", "fecha_pago"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    invoice_number = db.Column("factura_numero", db.String(30), db.ForeignKey("facturas.numero", ondelete="CASCADE"), nullable=False)
    method = db.Column("metodo", db.Enum(*PAYMENT_METHODS), nullable=False)
    amount = db.Column("monto", db.Numeric(14, 2), nullable=False)
    currency = db.Column("moneda", db.Enum("USD", "VES"), nullable=False)
    equivalent_usd = db.Column("equivalente_usd", db.Numeric(12, 2), nullable=False)
    rate = db.Column("tasa_usd_bs", db.Numeric(14, 4), nullable=False)
    reference = db.Column("referencia", db.String(80), nullable=False, default="")
    paid_at = db.Column("fecha_pago", db.DateTime, nullable=False, default=datetime.utcnow)
    validation_status = db.Column(
        "estado_validacion",
        db.Enum("POR_VALIDAR", "VALIDADO", "RECHAZADO"),
        nullable=False,
        default="VALIDADO",
        server_default="VALIDADO",
    )
    validated_by = db.Column("validado_por", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    validated_at = db.Column("validado_en", db.DateTime)
    created_by = db.Column("creado_por", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    invoice = db.relationship("Invoice", back_populates="payments")
    validator = db.relationship("User", foreign_keys=[validated_by])
    creator = db.relationship("User", foreign_keys=[created_by])


class InvoicePaymentReversal(db.Model):
    __tablename__ = "factura_pagos_reversos"
    __table_args__ = (
        UniqueConstraint("pago_id", name="uq_invoice_payment_reversal_payment"),
        CheckConstraint("monto > 0", name="ck_payment_reversal_amount_positive"),
        CheckConstraint("equivalente_usd > 0", name="ck_payment_reversal_equiv_positive"),
        Index("ix_invoice_payment_reversal_date_method", "reversado_en", "metodo"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    payment_id = db.Column(
        "pago_id",
        BIGINT(unsigned=True),
        db.ForeignKey("factura_pagos.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoice_number = db.Column(
        "factura_numero",
        db.String(30),
        db.ForeignKey("facturas.numero", ondelete="RESTRICT"),
        nullable=False,
    )
    method = db.Column("metodo", db.Enum(*PAYMENT_METHODS), nullable=False)
    amount = db.Column("monto", db.Numeric(14, 2), nullable=False)
    currency = db.Column("moneda", db.Enum("USD", "VES"), nullable=False)
    equivalent_usd = db.Column("equivalente_usd", db.Numeric(12, 2), nullable=False)
    rate = db.Column("tasa_usd_bs", db.Numeric(14, 4), nullable=False)
    reference = db.Column("referencia", db.String(80), nullable=False, default="")
    reason = db.Column("motivo", db.String(300), nullable=False)
    reversed_at = db.Column("reversado_en", db.DateTime, nullable=False, default=datetime.utcnow)
    created_by = db.Column("creado_por", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    payment = db.relationship("InvoicePayment")
    invoice = db.relationship("Invoice", back_populates="payment_reversals")
    creator = db.relationship("User")
    refund = db.relationship(
        "InvoicePaymentRefund",
        back_populates="reversal",
        uselist=False,
        lazy="selectin",
    )


class InvoicePaymentRefund(db.Model):
    __tablename__ = "factura_pagos_reembolsos"
    __table_args__ = (
        UniqueConstraint("reverso_id", name="uq_invoice_payment_refund_reversal"),
        Index("ix_invoice_payment_refund_date", "reembolsado_en"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    reversal_id = db.Column(
        "reverso_id",
        BIGINT(unsigned=True),
        db.ForeignKey("factura_pagos_reversos.id", ondelete="RESTRICT"),
        nullable=False,
    )
    refunded_at = db.Column("reembolsado_en", db.DateTime, nullable=False)
    reference = db.Column("referencia_reembolso", db.String(80), nullable=False)
    created_by = db.Column(
        "registrado_por",
        BIGINT(unsigned=True),
        db.ForeignKey("usuarios.id", ondelete="SET NULL"),
    )
    reversal = db.relationship("InvoicePaymentReversal", back_populates="refund")
    creator = db.relationship("User")


class LoanableEquipment(db.Model):
    __tablename__ = "equipos_prestables"
    __table_args__ = (
        CheckConstraint(
            "disponibilidad IN ('DISPONIBLE', 'PRESTADO', 'EN REPARACIÓN', 'DESINCORPORADO')",
            name="ck_loan_equipment_availability",
        ),
        Index("ix_loan_equipment_availability_name", "disponibilidad", "nombre"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    code = db.Column("codigo", db.String(60), nullable=False, unique=True)
    name = db.Column("nombre", db.String(150), nullable=False)
    manufacturer = db.Column("fabricante", db.String(150), nullable=False, default="", server_default="")
    equipment_type = db.Column("tipo", db.String(60), nullable=False, default="Otros", server_default="Otros")
    model = db.Column("modelo", db.String(150), nullable=False, default="", server_default="")
    serial_number = db.Column("numero_serie", db.String(100), nullable=False, default="", server_default="")
    serial_uc = db.Column("serial_uc", db.String(100), nullable=False, default="", server_default="")
    inventory_number = db.Column("numero_inventario", db.String(100), nullable=False, default="", server_default="")
    state = db.Column("estado", db.Enum("Bueno", "Dañado", "Reparar", "Desincorporar"), nullable=False, default="Bueno", server_default="Bueno")
    location = db.Column("lugar", db.String(150), nullable=False, default="", server_default="")
    alternate_user = db.Column("usuario_alternativo", db.String(150), nullable=False, default="", server_default="")
    quantity_reference = db.Column("referencia_cantidad", db.String(100), nullable=False, default="", server_default="")
    technical_description = db.Column("descripcion_tecnica", db.Text, nullable=False, default="")
    condition_notes = db.Column("observaciones_estado", db.String(500), nullable=False, default="")
    observations = db.Column("observaciones", db.Text, nullable=False, default="")
    availability = db.Column(
        "disponibilidad",
        db.Enum("DISPONIBLE", "PRESTADO", "EN REPARACIÓN", "DESINCORPORADO"),
        nullable=False,
        default="DISPONIBLE",
    )
    created_at = db.Column("creado_en", db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column("actualizado_en", db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
    loans = db.relationship("EquipmentLoan", back_populates="equipment")


class EquipmentLoan(db.Model):
    __tablename__ = "prestamos_equipos"
    __table_args__ = (
        CheckConstraint("estado IN ('PRESTADO', 'DEVUELTO')", name="ck_equipment_loan_status"),
        Index("ix_equipment_loan_status_date", "estado", "fecha_prestamo"),
        Index("ix_equipment_loan_equipment_status", "equipo_id", "estado"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    number = db.Column("numero", db.String(30), nullable=False, unique=True)
    equipment_id = db.Column("equipo_id", BIGINT(unsigned=True), db.ForeignKey("equipos_prestables.id", ondelete="RESTRICT"), nullable=False)
    delivered_by = db.Column("entregado_por_id", BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="RESTRICT"), nullable=False)
    deliverer_name_snapshot = db.Column("entregador_nombre", db.String(150), nullable=False)
    recipient_name = db.Column("receptor_nombre", db.String(150), nullable=False)
    recipient_identity = db.Column("receptor_identificacion", db.String(40), nullable=False)
    recipient_contact = db.Column("receptor_telefono_departamento", db.String(120), nullable=False)
    equipment_code_snapshot = db.Column("equipo_codigo", db.String(60), nullable=False)
    equipment_name_snapshot = db.Column("equipo_nombre", db.String(150), nullable=False)
    equipment_details_snapshot = db.Column("equipo_detalles", db.Text, nullable=False)
    loaned_at = db.Column("fecha_prestamo", db.DateTime, nullable=False, default=datetime.utcnow)
    expected_return_date = db.Column("fecha_prevista_devolucion", db.Date)
    status = db.Column("estado", db.Enum("PRESTADO", "DEVUELTO"), nullable=False, default="PRESTADO")
    returned_at = db.Column("fecha_devolucion", db.DateTime)
    condition_at_delivery = db.Column("condicion_entrega", db.String(500), nullable=False, default="")
    condition_at_return = db.Column("condicion_devolucion", db.String(500), nullable=False, default="")
    delivery_location = db.Column("lugar_entrega", db.String(150), nullable=False, default="")
    observations = db.Column("observaciones", db.Text, nullable=False, default="")
    delivery_signature = db.Column("firma_entrega", MEDIUMTEXT)
    recipient_signature = db.Column("firma_receptor", MEDIUMTEXT)
    created_at = db.Column("creado_en", db.DateTime, nullable=False, default=datetime.utcnow)
    equipment = db.relationship("LoanableEquipment", back_populates="loans")
    deliverer = db.relationship("User")


class Purchase(db.Model):
    __tablename__ = "compras"
    __table_args__ = (
        CheckConstraint("total_usd >= 0", name="ck_purchase_total_usd_nonnegative"),
        CheckConstraint("total_bs >= 0", name="ck_purchase_total_bs_nonnegative"),
        CheckConstraint("tasa_usd_bs > 0", name="ck_purchase_rate_positive"),
        Index("ix_purchase_date", "fecha"),
    )

    number = db.Column("numero", db.String(30), primary_key=True)
    date = db.Column("fecha", db.DateTime, nullable=False, default=datetime.utcnow)
    supplier = db.Column("proveedor", db.String(150), nullable=False)
    total = db.Column("total_usd", db.Numeric(12, 2), nullable=False)
    total_bs = db.Column("total_bs", db.Numeric(14, 2), nullable=False)
    rate = db.Column("tasa_usd_bs", db.Numeric(14, 4), nullable=False)
    payment_method = db.Column("metodo_pago", db.Enum(*PAYMENT_METHODS), nullable=False, default="Efectivo USD")
    created_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    items = db.relationship("PurchaseItem", cascade="all, delete-orphan", lazy="selectin")
    creator = db.relationship("User")


class PurchaseItem(db.Model):
    __tablename__ = "compra_items"
    __table_args__ = (
        CheckConstraint("cantidad > 0", name="ck_purchase_item_quantity"),
        CheckConstraint("presentation_quantity IS NULL OR presentation_quantity > 0", name="ck_purchase_item_presentation_quantity"),
        CheckConstraint("exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0", name="ck_purchase_item_rate_positive"),
        ForeignKeyConstraint(
            ["presentation_id", "producto_codigo"],
            ["product_presentations.id", "product_presentations.product_code"],
            name="fk_purchase_item_presentation_product",
            ondelete="RESTRICT",
            onupdate="CASCADE",
        ),
        Index("ix_purchase_items_presentation", "presentation_id", "producto_codigo"),
    )
    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    purchase_number = db.Column("compra_numero", db.String(30), db.ForeignKey("compras.numero", ondelete="CASCADE"), nullable=False)
    product_code = db.Column("producto_codigo", db.String(40), db.ForeignKey("productos.code", ondelete="RESTRICT"), nullable=False)
    product_name = db.Column("producto_nombre", db.String(120), nullable=False)
    quantity = db.Column("cantidad", db.Numeric(14, 4), nullable=False)
    unit_cost = db.Column("costo_unitario", db.Numeric(14, 4), nullable=False)
    subtotal = db.Column("subtotal_usd", db.Numeric(12, 2), nullable=False)
    presentation_id = db.Column(BIGINT(unsigned=True))
    presentation_quantity = db.Column(db.Integer)
    base_unit_delta = db.Column(db.Integer)
    exchange_rate_snapshot = db.Column(db.Numeric(14, 4))
    presentation = db.relationship("ProductPresentation")


class Expense(db.Model):
    __tablename__ = "egresos"
    __table_args__ = (
        CheckConstraint("monto_usd > 0", name="ck_expense_amount_positive"),
        CheckConstraint("tasa_usd_bs > 0", name="ck_expense_rate_positive"),
        Index("ix_expense_date", "fecha"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    date = db.Column("fecha", db.DateTime, nullable=False, default=datetime.utcnow)
    concept = db.Column("concepto", db.String(150), nullable=False)
    category = db.Column("categoria", db.String(60), nullable=False)
    amount = db.Column("monto_usd", db.Numeric(12, 2), nullable=False)
    method = db.Column("metodo_pago", db.Enum(*PAYMENT_METHODS), nullable=False)
    rate = db.Column("tasa_usd_bs", db.Numeric(14, 4), nullable=False)
    created_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    creator = db.relationship("User")


class Company(db.Model):
    __tablename__ = "empresa"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column("nombre", db.String(160), nullable=False)
    address = db.Column("direccion", db.String(250), nullable=False, default="")
    phone = db.Column("telefono", db.String(50), nullable=False, default="")
    email = db.Column(db.String(254), nullable=False, default="")
    ticket_message = db.Column("mensaje_ticket", db.String(250), nullable=False, default="")
    payment_destinations = db.Column("datos_pago", JSON, nullable=False, default=dict)
    updated_at = db.Column("actualizado_en", db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class CashClosing(db.Model):
    __tablename__ = "cierres_caja"
    __table_args__ = (
        UniqueConstraint("periodo_inicio", name="uq_cash_period_start"),
        Index("ix_cash_status_end", "estado", "periodo_fin"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    number = db.Column("numero", db.String(40), nullable=False, unique=True)
    period_start = db.Column("periodo_inicio", db.DateTime, nullable=False)
    period_end = db.Column("periodo_fin", db.DateTime)
    status = db.Column("estado", db.Enum("BORRADOR", "CONFIRMADO"), nullable=False, default="BORRADOR")
    opening_usd = db.Column("fondo_usd", db.Numeric(12, 2), nullable=False, default=Decimal("0"))
    opening_bs = db.Column("fondo_bs", db.Numeric(14, 2), nullable=False, default=Decimal("0"))
    observations = db.Column("observaciones", db.String(500), nullable=False, default="")
    created_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    confirmed_by = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    counts = db.relationship("CashClosingCount", cascade="all, delete-orphan", lazy="selectin")
    creator = db.relationship("User", foreign_keys=[created_by])
    confirmer = db.relationship("User", foreign_keys=[confirmed_by])


class CashClosingCount(db.Model):
    __tablename__ = "cierre_caja_conteos"
    __table_args__ = (UniqueConstraint("cierre_id", "metodo", name="uq_cash_count_method"),)

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    closing_id = db.Column("cierre_id", BIGINT(unsigned=True), db.ForeignKey("cierres_caja.id", ondelete="CASCADE"), nullable=False)
    method = db.Column("metodo", db.Enum(*PAYMENT_METHODS), nullable=False)
    currency = db.Column("moneda", db.Enum("USD", "VES"), nullable=False)
    expected = db.Column("esperado", db.Numeric(14, 2), nullable=False)
    counted = db.Column("contado", db.Numeric(14, 2), nullable=False)
    difference = db.Column("diferencia", db.Numeric(14, 2), nullable=False)


class AuditEvent(db.Model):
    __tablename__ = "auditoria"
    __table_args__ = (Index("ix_audit_occurred", "ocurrido_en"),)

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    occurred_at = db.Column("ocurrido_en", db.DateTime, nullable=False, default=datetime.utcnow)
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="SET NULL"))
    username = db.Column("usuario", db.String(80), nullable=False)
    role = db.Column("rol", db.String(20), nullable=False)
    module = db.Column("modulo", db.String(40), nullable=False)
    action = db.Column("accion", db.String(80), nullable=False)
    detail = db.Column("detalle", db.String(1000), nullable=False, default="")
    ip_address = db.Column("ip", db.String(45), nullable=False, default="")
    user = db.relationship("User")


class ServerSessionRecord(db.Model):
    __tablename__ = "sesiones_app"
    __table_args__ = (
        Index("ix_server_session_expiry", "expires_at"),
        Index("ix_server_session_user_id", "user_id"),
    )

    sid = db.Column("sid", db.String(64), primary_key=True)
    data = db.Column("data", JSON, nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="CASCADE"))


class Sequence(db.Model):
    __tablename__ = "secuencias"
    name = db.Column(db.String(20), primary_key=True)
    value = db.Column(BIGINT(unsigned=True), nullable=False, default=0)


class LoginAttempt(db.Model):
    __tablename__ = "login_attempts"
    __table_args__ = (
        Index("ix_login_attempts_ip_identifier", "ip_address", "identifier"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    ip_address = db.Column(db.String(45), nullable=False)
    identifier = db.Column(db.String(254), nullable=False)
    failed_count = db.Column(db.Integer, nullable=False, default=0)
    blocked_until = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class PasswordResetToken(db.Model):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        Index("ix_password_reset_user", "user_id"),
    )

    id = db.Column(BIGINT(unsigned=True), primary_key=True)
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey("usuarios.id", ondelete="CASCADE"), nullable=False)
    # Store only a hash of the reset token (raw token is sent to the user once).
    token_hash = db.Column(db.String(64), nullable=False, unique=True, index=True)
    expires_at = db.Column(db.DateTime, nullable=False)
    used = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    user = db.relationship("User")
