import argparse
import os
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text


MIGRATION = "001_align_enterprise_schema"
MIGRATION_PRECISION = "002_decimal_cost_precision"
MIGRATION_LOGIN = "003_login_attempts"
MIGRATION_RESET = "004_password_reset_tokens"
MIGRATION_COLUMNS = "005_legacy_columns"
MIGRATION_TAXES = "006_invoice_tax_split"
MIGRATION_LOANS_PAYMENTS = "007_loans_and_installments"
MIGRATION_PAYMENT_METHOD_UTF8 = "008_utf8_payment_method_enums"
MIGRATION_SESSION_REVERSALS = "009_session_revocations_and_payment_reversals"
MIGRATION_MANUAL_REFUNDS = "010_manual_payment_refunds"
MIGRATION_PASSWORD_RESET_HASH = "011_password_reset_token_hash"
MIGRATION_RECEIPT_TAX_DEFAULTS = "012_nonfiscal_receipt_defaults"
MIGRATION_HARDENING = "013_forensic_stock_financial_hardening"
MIGRATION_LOANABLE_EQUIPMENT_FIELDS = "014_loanable_equipment_catalog"


def table_exists(connection, table):
    return connection.execute(text("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table"), {"table": table}).scalar() > 0


def column_exists(connection, table, column):
    return connection.execute(text("SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND COLUMN_NAME = :column"), {"table": table, "column": column}).scalar() > 0


def index_exists(connection, table, index):
    return connection.execute(text("SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :table AND INDEX_NAME = :index"), {"table": table, "index": index}).scalar() > 0


def constraint_exists(connection, table, constraint):
    return connection.execute(text("""
        SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS
        WHERE CONSTRAINT_SCHEMA = DATABASE() AND TABLE_NAME = :table AND CONSTRAINT_NAME = :constraint
    """), {"table": table, "constraint": constraint}).scalar() > 0


def trigger_exists(connection, trigger):
    return connection.execute(text("""
        SELECT COUNT(*) FROM information_schema.TRIGGERS
        WHERE TRIGGER_SCHEMA = DATABASE() AND TRIGGER_NAME = :trigger
    """), {"trigger": trigger}).scalar() > 0


def ensure_migration_table(connection):
    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(80) NOT NULL PRIMARY KEY,
            applied_at DATETIME NOT NULL,
            checksum VARCHAR(64) NOT NULL DEFAULT ''
        ) ENGINE=InnoDB
    """))


def is_applied(connection, version):
    return connection.execute(text("SELECT COUNT(*) FROM schema_migrations WHERE version=:version"), {"version": version}).scalar() > 0


def mark_applied(connection, version):
    connection.execute(text("INSERT INTO schema_migrations(version, applied_at) VALUES (:version, UTC_TIMESTAMP())"), {"version": version})


def add_column(connection, table, column, definition):
    if not column_exists(connection, table, column):
        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def migration_001(connection):
    add_column(connection, "productos", "base_unit_name", "VARCHAR(30) NOT NULL DEFAULT 'unidad'")
    add_column(connection, "productos", "stock_base_units", "INT NULL")
    add_column(connection, "productos", "minimum_base_units", "INT NOT NULL DEFAULT 1")

    add_column(connection, "movimientos_inventario", "presentation_id", "BIGINT UNSIGNED NULL")
    add_column(connection, "movimientos_inventario", "presentation_quantity", "INT NULL")
    add_column(connection, "movimientos_inventario", "base_unit_delta", "INT NULL")
    add_column(connection, "movimientos_inventario", "exchange_rate_snapshot", "DECIMAL(14,4) NULL")
    add_column(connection, "movimientos_inventario", "amount_usd_snapshot", "DECIMAL(12,2) NULL")
    add_column(connection, "movimientos_inventario", "amount_ves_snapshot", "DECIMAL(12,2) NULL")

    add_column(connection, "factura_items", "presentation_id", "BIGINT UNSIGNED NULL")
    add_column(connection, "factura_items", "presentation_quantity", "INT NULL")
    add_column(connection, "factura_items", "base_unit_delta", "INT NULL")
    add_column(connection, "factura_items", "exchange_rate_snapshot", "DECIMAL(14,4) NULL")

    add_column(connection, "compra_items", "presentation_id", "BIGINT UNSIGNED NULL")
    add_column(connection, "compra_items", "presentation_quantity", "INT NULL")
    add_column(connection, "compra_items", "base_unit_delta", "INT NULL")
    add_column(connection, "compra_items", "exchange_rate_snapshot", "DECIMAL(14,4) NULL")

    for table, key_column in (("factura_items", "factura_numero"), ("compra_items", "compra_numero")):
        if table_exists(connection, "product_presentations"):
            if not index_exists(connection, table, f"ix_{table}_presentation"):
                connection.execute(text(f"ALTER TABLE {table} ADD KEY ix_{table}_presentation (presentation_id, producto_codigo)"))

    if table_exists(connection, "product_presentations"):
        if not constraint_exists(connection, "movimientos_inventario", "fk_movement_presentation_product"):
            connection.execute(text("""
                ALTER TABLE movimientos_inventario
                ADD CONSTRAINT fk_movement_presentation_product
                FOREIGN KEY (presentation_id, producto_codigo)
                REFERENCES product_presentations(id, product_code)
                ON DELETE RESTRICT ON UPDATE CASCADE
            """))

    # Backfill only if legacy stock and movements are integral. Never truncate decimals.
    rows = connection.execute(text("SELECT code, stock FROM productos")).all()
    for code, stock in rows:
        value = Decimal(str(stock))
        if value == value.to_integral_value():
            connection.execute(text("UPDATE productos SET stock_base_units = :value WHERE code = :code AND stock_base_units IS NULL"), {"value": int(value), "code": code})


def migration_003(connection):
    if not table_exists(connection, "login_attempts"):
        connection.execute(text("""
            CREATE TABLE login_attempts (
              id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
              ip_address VARCHAR(45) NOT NULL,
              identifier VARCHAR(254) NOT NULL,
              failed_count INT NOT NULL DEFAULT 0,
              blocked_until DATETIME NULL,
              created_at DATETIME NOT NULL,
              updated_at DATETIME NOT NULL,
              PRIMARY KEY (id),
              KEY ix_login_attempts_ip_identifier (ip_address, identifier)
            ) ENGINE=InnoDB
        """))


def migration_004(connection):
    if not table_exists(connection, "password_reset_tokens"):
        connection.execute(text("""
            CREATE TABLE password_reset_tokens (
              id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
              user_id BIGINT UNSIGNED NOT NULL,
              token VARCHAR(120) NOT NULL,
              expires_at DATETIME NOT NULL,
              used BOOLEAN NOT NULL DEFAULT FALSE,
              created_at DATETIME NOT NULL,
              PRIMARY KEY (id),
              UNIQUE KEY uq_reset_token (token),
              KEY ix_password_reset_user (user_id),
              CONSTRAINT fk_reset_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
            ) ENGINE=InnoDB
        """))


def migration_005(connection):
    add_column(connection, "factura_pagos", "referencia", "VARCHAR(80) NOT NULL DEFAULT ''")


def migration_006(connection):
    add_column(connection, "facturas", "iva_usd", "DECIMAL(12,2) NOT NULL DEFAULT 0")
    add_column(connection, "facturas", "igtf_usd", "DECIMAL(12,2) NOT NULL DEFAULT 0")


def migration_007(connection):
    invoice_columns = (
        ("identificacion_cliente", "VARCHAR(40) NOT NULL DEFAULT ''"),
        ("telefono_cliente", "VARCHAR(50) NOT NULL DEFAULT ''"),
        ("fecha_limite_pago", "DATE NULL"),
        ("llamada_pendiente", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("llamada_realizada_en", "DATETIME NULL"),
        ("llamada_realizada_por", "BIGINT UNSIGNED NULL"),
    )
    for column, definition in invoice_columns:
        add_column(connection, "facturas", column, definition)

    payment_columns = (
        ("fecha_pago", "DATETIME NULL"),
        ("estado_validacion", "ENUM('POR_VALIDAR', 'VALIDADO', 'RECHAZADO') NOT NULL DEFAULT 'VALIDADO'"),
        ("validado_por", "BIGINT UNSIGNED NULL"),
        ("validado_en", "DATETIME NULL"),
        ("creado_por", "BIGINT UNSIGNED NULL"),
    )
    for column, definition in payment_columns:
        add_column(connection, "factura_pagos", column, definition)
    connection.execute(text("""
        UPDATE factura_pagos p
        JOIN facturas f ON f.numero = p.factura_numero
        SET p.fecha_pago = f.emitida_en
        WHERE p.fecha_pago IS NULL
    """))
    connection.execute(text("""
        UPDATE factura_pagos p
        SET p.validado_en = p.fecha_pago
        WHERE p.estado_validacion = 'VALIDADO' AND p.validado_en IS NULL
    """))
    connection.execute(text("""
        UPDATE factura_pagos p
        JOIN facturas f ON f.numero = p.factura_numero
        SET p.creado_por = f.created_by
        WHERE p.creado_por IS NULL
    """))
    connection.execute(text(
        "ALTER TABLE factura_pagos MODIFY COLUMN fecha_pago DATETIME NOT NULL"
    ))

    connection.execute(text("""
        ALTER TABLE usuarios_permisos
        MODIFY COLUMN permission ENUM(
          'facturacion', 'productos', 'prestamos', 'compras', 'egresos', 'caja', 'reportes'
        ) NOT NULL
    """))

    if not index_exists(connection, "factura_pagos", "ix_invoice_payment_status_date"):
        connection.execute(text(
            "ALTER TABLE factura_pagos ADD KEY ix_invoice_payment_status_date (estado_validacion, fecha_pago)"
        ))
    if not constraint_exists(connection, "facturas", "fk_invoice_call_recorder"):
        connection.execute(text("""
            ALTER TABLE facturas ADD CONSTRAINT fk_invoice_call_recorder
            FOREIGN KEY (llamada_realizada_por) REFERENCES usuarios(id) ON DELETE SET NULL
        """))
    if not constraint_exists(connection, "factura_pagos", "fk_invoice_payment_validator"):
        connection.execute(text("""
            ALTER TABLE factura_pagos ADD CONSTRAINT fk_invoice_payment_validator
            FOREIGN KEY (validado_por) REFERENCES usuarios(id) ON DELETE SET NULL
        """))
    if not constraint_exists(connection, "factura_pagos", "fk_invoice_payment_creator"):
        connection.execute(text("""
            ALTER TABLE factura_pagos ADD CONSTRAINT fk_invoice_payment_creator
            FOREIGN KEY (creado_por) REFERENCES usuarios(id) ON DELETE SET NULL
        """))
    if not constraint_exists(connection, "factura_pagos", "ck_invoice_payment_amount_positive"):
        connection.execute(text("""
            ALTER TABLE factura_pagos ADD CONSTRAINT ck_invoice_payment_amount_positive
            CHECK (monto > 0)
        """))

    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS equipos_prestables (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          codigo VARCHAR(60) NOT NULL,
          nombre VARCHAR(150) NOT NULL,
          descripcion_tecnica TEXT NOT NULL,
          observaciones_estado VARCHAR(500) NOT NULL DEFAULT '',
          disponibilidad ENUM('DISPONIBLE', 'PRESTADO') NOT NULL DEFAULT 'DISPONIBLE',
          creado_en DATETIME NOT NULL,
          actualizado_en DATETIME NOT NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_loan_equipment_code (codigo),
          KEY ix_loan_equipment_availability_name (disponibilidad, nombre)
        ) ENGINE=InnoDB
    """))
    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS prestamos_equipos (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          numero VARCHAR(30) NOT NULL,
          equipo_id BIGINT UNSIGNED NOT NULL,
          entregado_por_id BIGINT UNSIGNED NOT NULL,
          entregador_nombre VARCHAR(150) NOT NULL,
          receptor_nombre VARCHAR(150) NOT NULL,
          receptor_identificacion VARCHAR(40) NOT NULL,
          receptor_telefono_departamento VARCHAR(120) NOT NULL,
          equipo_codigo VARCHAR(60) NOT NULL,
          equipo_nombre VARCHAR(150) NOT NULL,
          equipo_detalles TEXT NOT NULL,
          fecha_prestamo DATETIME NOT NULL,
          fecha_prevista_devolucion DATE NULL,
          estado ENUM('PRESTADO', 'DEVUELTO') NOT NULL DEFAULT 'PRESTADO',
          fecha_devolucion DATETIME NULL,
          condicion_entrega VARCHAR(500) NOT NULL DEFAULT '',
          condicion_devolucion VARCHAR(500) NOT NULL DEFAULT '',
          lugar_entrega VARCHAR(150) NOT NULL DEFAULT '',
          observaciones TEXT NOT NULL,
          firma_entrega MEDIUMTEXT NULL,
          firma_receptor MEDIUMTEXT NULL,
          creado_en DATETIME NOT NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_equipment_loan_number (numero),
          KEY ix_equipment_loan_status_date (estado, fecha_prestamo),
          KEY ix_equipment_loan_equipment_status (equipo_id, estado),
          CONSTRAINT fk_equipment_loan_equipment FOREIGN KEY (equipo_id)
            REFERENCES equipos_prestables(id) ON DELETE RESTRICT,
          CONSTRAINT fk_equipment_loan_deliverer FOREIGN KEY (entregado_por_id)
            REFERENCES usuarios(id) ON DELETE RESTRICT
        ) ENGINE=InnoDB
    """))
    add_column(connection, "prestamos_equipos", "entregador_nombre", "VARCHAR(150) NOT NULL DEFAULT ''")
    connection.execute(text("""
        UPDATE prestamos_equipos p
        JOIN usuarios u ON u.id = p.entregado_por_id
        SET p.entregador_nombre = u.full_name
        WHERE p.entregador_nombre = ''
    """))


def migration_008(connection):
    payment_method_enum = (
        "ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', "
        "'Punto de Venta') CHARACTER SET utf8mb4 "
        "COLLATE utf8mb4_0900_ai_ci NOT NULL"
    )
    for table, column in (
        ("factura_pagos", "metodo"),
        ("compras", "metodo_pago"),
        ("egresos", "metodo_pago"),
        ("cierre_caja_conteos", "metodo"),
    ):
        if not table_exists(connection, table) or not column_exists(connection, table, column):
            raise RuntimeError(f"No se encontró la columna esperada {table}.{column}")
        connection.execute(text(
            f"ALTER TABLE `{table}` MODIFY COLUMN `{column}` {payment_method_enum}"
        ))


def migration_009(connection):
    add_column(connection, "usuarios", "session_version", "INT NOT NULL DEFAULT 1")
    add_column(connection, "sesiones_app", "user_id", "BIGINT UNSIGNED NULL")
    if table_exists(connection, "sesiones_app"):
        connection.execute(text("""
            UPDATE sesiones_app s
            JOIN usuarios u
              ON u.id = CAST(JSON_UNQUOTE(JSON_EXTRACT(s.data, '$.user_id')) AS UNSIGNED)
            SET s.user_id = u.id
            WHERE s.user_id IS NULL
              AND JSON_EXTRACT(s.data, '$.user_id') IS NOT NULL
        """))
        if not index_exists(connection, "sesiones_app", "ix_server_session_user_id"):
            connection.execute(text(
                "ALTER TABLE sesiones_app ADD KEY ix_server_session_user_id (user_id)"
            ))
        if not constraint_exists(connection, "sesiones_app", "fk_server_session_user"):
            connection.execute(text("""
                ALTER TABLE sesiones_app ADD CONSTRAINT fk_server_session_user
                FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
            """))

    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS factura_pagos_reversos (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          pago_id BIGINT UNSIGNED NOT NULL,
          factura_numero VARCHAR(30) NOT NULL,
          metodo ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', 'Punto de Venta') NOT NULL,
          monto NUMERIC(14,2) NOT NULL,
          moneda ENUM('USD', 'VES') NOT NULL,
          equivalente_usd NUMERIC(12,2) NOT NULL,
          tasa_usd_bs NUMERIC(14,4) NOT NULL,
          referencia VARCHAR(80) NOT NULL DEFAULT '',
          motivo VARCHAR(300) NOT NULL,
          reversado_en DATETIME NOT NULL,
          creado_por BIGINT UNSIGNED NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_invoice_payment_reversal_payment (pago_id),
          KEY ix_invoice_payment_reversal_date_method (reversado_en, metodo),
          CONSTRAINT fk_payment_reversal_payment
            FOREIGN KEY (pago_id) REFERENCES factura_pagos(id) ON DELETE RESTRICT,
          CONSTRAINT fk_payment_reversal_invoice
            FOREIGN KEY (factura_numero) REFERENCES facturas(numero) ON DELETE RESTRICT,
          CONSTRAINT fk_payment_reversal_creator
            FOREIGN KEY (creado_por) REFERENCES usuarios(id) ON DELETE SET NULL,
          CONSTRAINT ck_payment_reversal_amount_positive CHECK (monto > 0),
          CONSTRAINT ck_payment_reversal_equiv_positive CHECK (equivalente_usd > 0)
        ) ENGINE=InnoDB
    """))
    if not trigger_exists(connection, "invoice_payment_reversal_no_update"):
        connection.execute(text("""
            CREATE TRIGGER invoice_payment_reversal_no_update
            BEFORE UPDATE ON factura_pagos_reversos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un reverso de pago es inmutable'
        """))
    if not trigger_exists(connection, "invoice_payment_reversal_no_delete"):
        connection.execute(text("""
            CREATE TRIGGER invoice_payment_reversal_no_delete
            BEFORE DELETE ON factura_pagos_reversos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un reverso de pago no se puede eliminar'
        """))


def migration_010(connection):
    connection.execute(text("""
        CREATE TABLE IF NOT EXISTS factura_pagos_reembolsos (
          id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
          reverso_id BIGINT UNSIGNED NOT NULL,
          reembolsado_en DATETIME NOT NULL,
          referencia_reembolso VARCHAR(80) NOT NULL,
          registrado_por BIGINT UNSIGNED NULL,
          PRIMARY KEY (id),
          UNIQUE KEY uq_invoice_payment_refund_reversal (reverso_id),
          KEY ix_invoice_payment_refund_date (reembolsado_en),
          CONSTRAINT fk_invoice_payment_refund_reversal
            FOREIGN KEY (reverso_id) REFERENCES factura_pagos_reversos(id) ON DELETE RESTRICT,
          CONSTRAINT fk_invoice_payment_refund_creator
            FOREIGN KEY (registrado_por) REFERENCES usuarios(id) ON DELETE SET NULL
        ) ENGINE=InnoDB
    """))
    if not trigger_exists(connection, "invoice_payment_refund_no_update"):
        connection.execute(text("""
            CREATE TRIGGER invoice_payment_refund_no_update
            BEFORE UPDATE ON factura_pagos_reembolsos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un registro de reembolso es inmutable'
        """))
    if not trigger_exists(connection, "invoice_payment_refund_no_delete"):
        connection.execute(text("""
            CREATE TRIGGER invoice_payment_refund_no_delete
            BEFORE DELETE ON factura_pagos_reembolsos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un registro de reembolso no se puede eliminar'
        """))

def migration_011(connection):
    # Security hardening: store only a hash of password-reset tokens.
    if not table_exists(connection, "password_reset_tokens"):
        return
    if not column_exists(connection, "password_reset_tokens", "token_hash"):
        add_column(connection, "password_reset_tokens", "token_hash", "CHAR(64) NULL")
    # Invalidate any legacy plaintext tokens (cannot be safely migrated to the new hash scheme).
    if column_exists(connection, "password_reset_tokens", "token"):
        connection.execute(text("UPDATE password_reset_tokens SET used = 1 WHERE used = 0"))
        # Drop legacy plaintext token column/index.
        if index_exists(connection, "password_reset_tokens", "uq_reset_token"):
            connection.execute(text("ALTER TABLE password_reset_tokens DROP INDEX uq_reset_token"))
        if index_exists(connection, "password_reset_tokens", "ix_password_reset_token"):
            connection.execute(text("ALTER TABLE password_reset_tokens DROP INDEX ix_password_reset_token"))
        connection.execute(text("ALTER TABLE password_reset_tokens DROP COLUMN token"))
    # Ensure hash column is non-null + unique/indexed.
    connection.execute(text("UPDATE password_reset_tokens SET token_hash = '' WHERE token_hash IS NULL"))
    connection.execute(text("ALTER TABLE password_reset_tokens MODIFY COLUMN token_hash CHAR(64) NOT NULL"))
    if not index_exists(connection, "password_reset_tokens", "uq_reset_token_hash"):
        # remove rows with empty hash collisions defensively (should not exist)
        connection.execute(text("DELETE FROM password_reset_tokens WHERE token_hash = ''"))
        connection.execute(text("ALTER TABLE password_reset_tokens ADD UNIQUE KEY uq_reset_token_hash (token_hash)"))
    if index_exists(connection, "password_reset_tokens", "ix_password_reset_hash"):
        connection.execute(text("ALTER TABLE password_reset_tokens DROP INDEX ix_password_reset_hash"))


def migration_012(connection):
    if not table_exists(connection, "factura_items"):
        return
    if column_exists(connection, "factura_items", "impuesto_tipo"):
        connection.execute(text(
            "ALTER TABLE factura_items MODIFY COLUMN impuesto_tipo "
            "ENUM('exento', 'iva') NOT NULL DEFAULT 'exento'"
        ))
    if column_exists(connection, "factura_items", "impuesto_porcentaje"):
        connection.execute(text(
            "ALTER TABLE factura_items MODIFY COLUMN impuesto_porcentaje "
            "NUMERIC(5,2) NOT NULL DEFAULT 0"
        ))



def migration_014(connection):
    if not table_exists(connection, "equipos_prestables"):
        return
    columns = (
        ("fabricante", "VARCHAR(150) NOT NULL DEFAULT ''"),
        ("tipo", "VARCHAR(60) NOT NULL DEFAULT 'Otros'"),
        ("modelo", "VARCHAR(150) NOT NULL DEFAULT ''"),
        ("numero_serie", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("serial_uc", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("numero_inventario", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("estado", "ENUM('Bueno', 'Dañado', 'Reparar', 'Desincorporar') NOT NULL DEFAULT 'Bueno'"),
        ("lugar", "VARCHAR(150) NOT NULL DEFAULT ''"),
        ("usuario_alternativo", "VARCHAR(150) NOT NULL DEFAULT ''"),
        ("referencia_cantidad", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("observaciones", "TEXT NOT NULL"),
    )
    for column, definition in columns:
        add_column(connection, "equipos_prestables", column, definition)
    connection.execute(text(
        "ALTER TABLE equipos_prestables MODIFY COLUMN disponibilidad "
        "ENUM('DISPONIBLE', 'PRESTADO', 'EN REPARACIÓN', 'DESINCORPORADO') "
        "NOT NULL DEFAULT 'DISPONIBLE'"
    ))
    if not index_exists(connection, "equipos_prestables", "ix_loan_equipment_state_location"):
        connection.execute(text(
            "ALTER TABLE equipos_prestables "
            "ADD KEY ix_loan_equipment_state_location (estado, lugar)"
        ))
    if not constraint_exists(connection, "equipos_prestables", "ck_loan_equipment_availability"):
        connection.execute(text("""
            ALTER TABLE equipos_prestables ADD CONSTRAINT ck_loan_equipment_availability
            CHECK (disponibilidad IN (
              'DISPONIBLE', 'PRESTADO', 'EN REPARACIÓN', 'DESINCORPORADO'
            ))
        """))


def migration_002(connection):
    tables = (
        ("productos", "costo"),
        ("product_presentations", "cost_usd"),
        ("movimientos_inventario", "costo_unitario"),
        ("factura_items", "costo_unitario"),
        ("compra_items", "costo_unitario"),
    )
    for table, column in tables:
        if table_exists(connection, table) and column_exists(connection, table, column):
            connection.execute(text(
                f"ALTER TABLE `{table}` MODIFY COLUMN `{column}` DECIMAL(14,4) NOT NULL"
            ))


def migration_013(connection):
    precision_columns = (
        ("productos", "costo", "DECIMAL(14,4) NOT NULL DEFAULT 0"),
        ("product_presentations", "cost_usd", "DECIMAL(14,4) NOT NULL"),
        ("compra_items", "costo_unitario", "DECIMAL(14,4) NOT NULL"),
        ("factura_items", "costo_unitario", "DECIMAL(14,4) NOT NULL"),
        ("factura_items", "precio_unitario", "DECIMAL(14,4) NOT NULL"),
        ("movimientos_inventario", "costo_unitario", "DECIMAL(14,4) NOT NULL"),
    )
    for table, column, definition in precision_columns:
        if table_exists(connection, table) and column_exists(connection, table, column):
            connection.execute(text(
                f"ALTER TABLE `{table}` MODIFY COLUMN `{column}` {definition}"
            ))

    if table_exists(connection, "password_reset_tokens") and index_exists(
        connection, "password_reset_tokens", "ix_password_reset_hash"
    ):
        connection.execute(text(
            "ALTER TABLE password_reset_tokens DROP INDEX ix_password_reset_hash"
        ))

    if table_exists(connection, "productos") and column_exists(
        connection, "productos", "stock_base_units"
    ):
        mismatched_stock = connection.execute(text("""
            SELECT code FROM productos
            WHERE stock_base_units IS NOT NULL AND stock <> stock_base_units
            LIMIT 1
        """)).scalar()
        if mismatched_stock is not None:
            raise RuntimeError(
                "No se puede sincronizar productos.stock con stock_base_units: "
                f"el producto {mismatched_stock} tiene valores distintos."
            )
        fractional_stock = connection.execute(text("""
            SELECT code FROM productos
            WHERE stock_base_units IS NULL AND stock <> FLOOR(stock)
            LIMIT 1
        """)).scalar()
        if fractional_stock is not None:
            raise RuntimeError(
                "No se puede sincronizar productos.stock con stock_base_units: "
                f"el producto {fractional_stock} tiene stock fraccionario que requiere "
                "reconciliación explícita en unidades base."
            )
        connection.execute(text("""
            UPDATE productos
            SET stock_base_units = CAST(stock AS SIGNED)
            WHERE stock_base_units IS NULL
        """))
        connection.execute(text(
            "ALTER TABLE productos MODIFY COLUMN stock_base_units INT NOT NULL DEFAULT 0"
        ))
        if not constraint_exists(connection, "productos", "ck_product_stock_base_sync"):
            connection.execute(text("""
                ALTER TABLE productos
                ADD CONSTRAINT ck_product_stock_base_sync
                CHECK (stock_base_units >= 0 AND stock = stock_base_units)
            """))

    checks = (
        ("productos", "ck_product_stock_nonnegative", "stock >= 0"),
        ("productos", "ck_product_min_nonnegative", "stock_min >= 0"),
        ("productos", "ck_product_stock_base_nonnegative", "stock_base_units >= 0"),
        ("productos", "ck_product_minimum_base_positive", "minimum_base_units >= 1"),
        ("product_presentations", "ck_presentation_cost_nonnegative", "cost_usd >= 0"),
        ("compras", "ck_purchase_total_usd_nonnegative", "total_usd >= 0"),
        ("compras", "ck_purchase_total_bs_nonnegative", "total_bs >= 0"),
        ("compras", "ck_purchase_rate_positive", "tasa_usd_bs > 0"),
        ("egresos", "ck_expense_amount_positive", "monto_usd > 0"),
        ("egresos", "ck_expense_rate_positive", "tasa_usd_bs > 0"),
    )
    for table, constraint, expression in checks:
        if table_exists(connection, table) and not constraint_exists(connection, table, constraint):
            connection.execute(text(
                f"ALTER TABLE `{table}` ADD CONSTRAINT `{constraint}` CHECK ({expression})"
            ))

    trigger_definitions = {
        "usuarios_no_delete": """
            CREATE TRIGGER usuarios_no_delete
            BEFORE DELETE ON usuarios FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Las cuentas se desactivan; no se eliminan de la base de datos'
        """,
        "auditoria_no_update": """
            CREATE TRIGGER auditoria_no_update
            BEFORE UPDATE ON auditoria FOR EACH ROW
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La bitácora de auditoría es append-only'
        """,
        "auditoria_no_delete": """
            CREATE TRIGGER auditoria_no_delete
            BEFORE DELETE ON auditoria FOR EACH ROW
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La bitácora de auditoría es append-only'
        """,
        "inventory_movement_no_update": """
            CREATE TRIGGER inventory_movement_no_update
            BEFORE UPDATE ON movimientos_inventario FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'El Kardex es inmutable; registra un movimiento compensatorio'
        """,
        "inventory_movement_no_delete": """
            CREATE TRIGGER inventory_movement_no_delete
            BEFORE DELETE ON movimientos_inventario FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'El Kardex es inmutable; no se pueden eliminar movimientos'
        """,
        "cierre_confirmado_no_update": """
            CREATE TRIGGER cierre_confirmado_no_update
            BEFORE UPDATE ON cierres_caja FOR EACH ROW
            BEGIN
              IF OLD.estado = 'CONFIRMADO' THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un cierre confirmado es inmutable';
              END IF;
            END
        """,
        "cierre_confirmado_no_delete": """
            CREATE TRIGGER cierre_confirmado_no_delete
            BEFORE DELETE ON cierres_caja FOR EACH ROW
            BEGIN
              IF OLD.estado = 'CONFIRMADO' THEN
                SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un cierre confirmado es inmutable';
              END IF;
            END
        """,
        "conteo_cierre_no_insert_confirmado": """
            CREATE TRIGGER conteo_cierre_no_insert_confirmado
            BEFORE INSERT ON cierre_caja_conteos FOR EACH ROW
            BEGIN
              IF (SELECT estado FROM cierres_caja WHERE id = NEW.cierre_id) = 'CONFIRMADO' THEN
                SIGNAL SQLSTATE '45000'
                  SET MESSAGE_TEXT = 'No se pueden agregar conteos a un cierre confirmado';
              END IF;
            END
        """,
        "conteo_cierre_no_update_confirmado": """
            CREATE TRIGGER conteo_cierre_no_update_confirmado
            BEFORE UPDATE ON cierre_caja_conteos FOR EACH ROW
            BEGIN
              IF (SELECT estado FROM cierres_caja WHERE id = OLD.cierre_id) = 'CONFIRMADO' THEN
                SIGNAL SQLSTATE '45000'
                  SET MESSAGE_TEXT = 'No se pueden modificar conteos de un cierre confirmado';
              END IF;
            END
        """,
        "conteo_cierre_no_delete_confirmado": """
            CREATE TRIGGER conteo_cierre_no_delete_confirmado
            BEFORE DELETE ON cierre_caja_conteos FOR EACH ROW
            BEGIN
              IF (SELECT estado FROM cierres_caja WHERE id = OLD.cierre_id) = 'CONFIRMADO' THEN
                SIGNAL SQLSTATE '45000'
                  SET MESSAGE_TEXT = 'No se pueden eliminar conteos de un cierre confirmado';
              END IF;
            END
        """,
        "invoice_payment_reversal_no_update": """
            CREATE TRIGGER invoice_payment_reversal_no_update
            BEFORE UPDATE ON factura_pagos_reversos FOR EACH ROW
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un reverso de pago es inmutable'
        """,
        "invoice_payment_reversal_no_delete": """
            CREATE TRIGGER invoice_payment_reversal_no_delete
            BEFORE DELETE ON factura_pagos_reversos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un reverso de pago no se puede eliminar'
        """,
        "invoice_payment_refund_no_update": """
            CREATE TRIGGER invoice_payment_refund_no_update
            BEFORE UPDATE ON factura_pagos_reembolsos FOR EACH ROW
            SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un registro de reembolso es inmutable'
        """,
        "invoice_payment_refund_no_delete": """
            CREATE TRIGGER invoice_payment_refund_no_delete
            BEFORE DELETE ON factura_pagos_reembolsos FOR EACH ROW
            SIGNAL SQLSTATE '45000'
              SET MESSAGE_TEXT = 'Un registro de reembolso no se puede eliminar'
        """,
    }
    trigger_tables = {
        "usuarios_no_delete": "usuarios",
        "auditoria_no_update": "auditoria",
        "auditoria_no_delete": "auditoria",
        "inventory_movement_no_update": "movimientos_inventario",
        "inventory_movement_no_delete": "movimientos_inventario",
        "cierre_confirmado_no_update": "cierres_caja",
        "cierre_confirmado_no_delete": "cierres_caja",
        "conteo_cierre_no_insert_confirmado": "cierre_caja_conteos",
        "conteo_cierre_no_update_confirmado": "cierre_caja_conteos",
        "conteo_cierre_no_delete_confirmado": "cierre_caja_conteos",
        "invoice_payment_reversal_no_update": "factura_pagos_reversos",
        "invoice_payment_reversal_no_delete": "factura_pagos_reversos",
        "invoice_payment_refund_no_update": "factura_pagos_reembolsos",
        "invoice_payment_refund_no_delete": "factura_pagos_reembolsos",
    }
    for trigger, definition in trigger_definitions.items():
        if not table_exists(connection, trigger_tables[trigger]):
            raise RuntimeError(
                f"No se puede instalar el trigger {trigger}: "
                f"falta la tabla {trigger_tables[trigger]}."
            )
        if not trigger_exists(connection, trigger):
            connection.execute(text(definition))


def load_local_env():
    env_file = Path(__file__).with_name(".env")
    if not env_file.exists():
        return
    for raw_line in env_file.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not os.environ.get(key):
            os.environ[key] = value.strip()


def migrate():
    load_local_env()
    from app import create_app
    from app.models import db
    migration_url = os.environ.get("MIGRATION_DATABASE_URL")
    if not migration_url:
        raise RuntimeError("Configura MIGRATION_DATABASE_URL para ejecutar las migraciones.")
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": migration_url,
    })
    with app.app_context():
        with db.engine.begin() as connection:
            ensure_migration_table(connection)
            if not is_applied(connection, MIGRATION):
                migration_001(connection)
                mark_applied(connection, MIGRATION)
                print(f"Aplicada migración {MIGRATION}")
            else:
                print(f"Migración {MIGRATION} ya aplicada")
            if not is_applied(connection, MIGRATION_PRECISION):
                migration_002(connection)
                mark_applied(connection, MIGRATION_PRECISION)
                print(f"Aplicada migración {MIGRATION_PRECISION}")
            else:
                print(f"Migración {MIGRATION_PRECISION} ya aplicada")
            if not is_applied(connection, MIGRATION_LOGIN):
                migration_003(connection)
                mark_applied(connection, MIGRATION_LOGIN)
                print(f"Aplicada migración {MIGRATION_LOGIN}")
            else:
                print(f"Migración {MIGRATION_LOGIN} ya aplicada")
            if not is_applied(connection, MIGRATION_RESET):
                migration_004(connection)
                mark_applied(connection, MIGRATION_RESET)
                print(f"Aplicada migración {MIGRATION_RESET}")
            else:
                print(f"Migración {MIGRATION_RESET} ya aplicada")
            if not is_applied(connection, MIGRATION_COLUMNS):
                migration_005(connection)
                mark_applied(connection, MIGRATION_COLUMNS)
                print(f"Aplicada migración {MIGRATION_COLUMNS}")
            else:
                print(f"Migración {MIGRATION_COLUMNS} ya aplicada")
            if not is_applied(connection, MIGRATION_TAXES):
                migration_006(connection)
                mark_applied(connection, MIGRATION_TAXES)
                print(f"Aplicada migración {MIGRATION_TAXES}")
            else:
                print(f"Migración {MIGRATION_TAXES} ya aplicada")
            if not is_applied(connection, MIGRATION_LOANS_PAYMENTS):
                migration_007(connection)
                mark_applied(connection, MIGRATION_LOANS_PAYMENTS)
                print(f"Aplicada migración {MIGRATION_LOANS_PAYMENTS}")
            else:
                print(f"Migración {MIGRATION_LOANS_PAYMENTS} ya aplicada")
            if not is_applied(connection, MIGRATION_PAYMENT_METHOD_UTF8):
                migration_008(connection)
                mark_applied(connection, MIGRATION_PAYMENT_METHOD_UTF8)
                print(f"Aplicada migración {MIGRATION_PAYMENT_METHOD_UTF8}")
            else:
                print(f"Migración {MIGRATION_PAYMENT_METHOD_UTF8} ya aplicada")
            if not is_applied(connection, MIGRATION_SESSION_REVERSALS):
                migration_009(connection)
                mark_applied(connection, MIGRATION_SESSION_REVERSALS)
                print(f"Aplicada migración {MIGRATION_SESSION_REVERSALS}")
            else:
                print(f"Migración {MIGRATION_SESSION_REVERSALS} ya aplicada")
            if not is_applied(connection, MIGRATION_MANUAL_REFUNDS):
                migration_010(connection)
                mark_applied(connection, MIGRATION_MANUAL_REFUNDS)
                print(f"Aplicada migración {MIGRATION_MANUAL_REFUNDS}")
            else:
                print(f"Migración {MIGRATION_MANUAL_REFUNDS} ya aplicada")
            if not is_applied(connection, MIGRATION_PASSWORD_RESET_HASH):
                migration_011(connection)
                mark_applied(connection, MIGRATION_PASSWORD_RESET_HASH)
                print(f"Aplicada migración {MIGRATION_PASSWORD_RESET_HASH}")
            else:
                print(f"Migración {MIGRATION_PASSWORD_RESET_HASH} ya aplicada")
            if not is_applied(connection, MIGRATION_RECEIPT_TAX_DEFAULTS):
                migration_012(connection)
                mark_applied(connection, MIGRATION_RECEIPT_TAX_DEFAULTS)
                print(f"Aplicada migración {MIGRATION_RECEIPT_TAX_DEFAULTS}")
            else:
                print(f"Migración {MIGRATION_RECEIPT_TAX_DEFAULTS} ya aplicada")
            if not is_applied(connection, MIGRATION_HARDENING):
                migration_013(connection)
                mark_applied(connection, MIGRATION_HARDENING)
                print(f"Aplicada migración {MIGRATION_HARDENING}")
            else:
                print(f"Migración {MIGRATION_HARDENING} ya aplicada")
            if not is_applied(connection, MIGRATION_LOANABLE_EQUIPMENT_FIELDS):
                migration_014(connection)
                mark_applied(connection, MIGRATION_LOANABLE_EQUIPMENT_FIELDS)
                print(f"Aplicada migración {MIGRATION_LOANABLE_EQUIPMENT_FIELDS}")
            else:
                print(f"Migración {MIGRATION_LOANABLE_EQUIPMENT_FIELDS} ya aplicada")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.parse_args()
    migrate()
