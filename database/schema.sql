-- ============================================================================
-- FUNDAPROFACES v3 - ESQUEMA UNICO DE BASE DE DATOS MySQL 8
-- ============================================================================
-- Archivo unico con todo el esquema: usuarios, permisos, productos,
-- inventario independiente de equipos prestables, constancias, pagos/reversos y facturas,
-- proveedores, presentaciones, tasas, compras, egresos, movimientos,
-- importaciones, cierres de caja, auditoria, sesiones,
-- seguridad de acceso (login_attempts) y recuperacion (password_reset_tokens).
-- MySQL lo ejecuta automaticamente al crear la base (docker-entrypoint-initdb.d).
-- ============================================================================

SET NAMES utf8mb4;

CREATE DATABASE IF NOT EXISTS fundaprofaces_v3
  CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE fundaprofaces_v3;

CREATE TABLE IF NOT EXISTS usuarios (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  username VARCHAR(80) NOT NULL,
  email VARCHAR(254) NOT NULL,
  full_name VARCHAR(150) NOT NULL,
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('root', 'admin') NOT NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  must_change_password BOOLEAN NOT NULL DEFAULT TRUE,
  session_version INT NOT NULL DEFAULT 1,
  is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
  deleted_at DATETIME NULL,
  deleted_by BIGINT UNSIGNED NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_users_username (username),
  UNIQUE KEY uq_users_email (email),
  KEY ix_user_deleted_active (is_deleted, is_active),
  CONSTRAINT fk_user_deleted_by FOREIGN KEY (deleted_by) REFERENCES usuarios(id) ON DELETE SET NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS usuarios_permisos (
  user_id BIGINT UNSIGNED NOT NULL,
  permission ENUM('facturacion', 'productos', 'prestamos', 'compras', 'egresos', 'caja', 'reportes') NOT NULL,
  PRIMARY KEY (user_id, permission),
  CONSTRAINT fk_user_permissions_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS productos (
  code VARCHAR(40) NOT NULL,
  barcode VARCHAR(60) NULL,
  nombre VARCHAR(120) NOT NULL,
  categoria VARCHAR(60) NOT NULL,
  unidad VARCHAR(20) NOT NULL,
  stock NUMERIC(14,4) NOT NULL DEFAULT 0,
  stock_min NUMERIC(14,4) NOT NULL DEFAULT 0,
  base_unit_name VARCHAR(30) NOT NULL DEFAULT 'unidad',
  stock_base_units INT NOT NULL DEFAULT 0,
  minimum_base_units INT NOT NULL DEFAULT 1,
  costo DECIMAL(14,4) NOT NULL DEFAULT 0,
  precio NUMERIC(12,2) NOT NULL,
  impuesto_tipo ENUM('exento', 'iva') NOT NULL DEFAULT 'exento',
  impuesto_porcentaje NUMERIC(5,2) NOT NULL DEFAULT 0,
  activo BOOLEAN NOT NULL DEFAULT TRUE,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (code),
  KEY ix_product_barcode (barcode),
  KEY ix_product_name_active (nombre, activo),
  CONSTRAINT ck_product_stock_nonnegative CHECK (stock >= 0),
  CONSTRAINT ck_product_min_nonnegative CHECK (stock_min >= 0),
  CONSTRAINT ck_product_stock_base_nonnegative CHECK (stock_base_units >= 0),
  CONSTRAINT ck_product_stock_base_sync CHECK (stock = stock_base_units),
  CONSTRAINT ck_product_minimum_base_positive CHECK (minimum_base_units >= 1)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS proveedores (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  name VARCHAR(150) NOT NULL,
  email VARCHAR(254) NULL,
  phone VARCHAR(50) NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY ix_supplier_active_name (is_active, name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS productos_proveedor (
  supplier_id BIGINT UNSIGNED NOT NULL,
  product_code VARCHAR(40) NOT NULL,
  supplier_code VARCHAR(80) NOT NULL,
  PRIMARY KEY (supplier_id, product_code),
  UNIQUE KEY uq_supplier_product_code (supplier_id, supplier_code),
  KEY ix_supplier_product_product (product_code),
  CONSTRAINT fk_supplier_product_supplier FOREIGN KEY (supplier_id) REFERENCES proveedores(id) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_supplier_product_product FOREIGN KEY (product_code) REFERENCES productos(code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_supplier_code_normalized CHECK (
    supplier_code = UPPER(TRIM(supplier_code)) AND supplier_code NOT REGEXP '[^A-Z0-9._/-]'
  )
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS product_presentations (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  product_code VARCHAR(40) NOT NULL,
  name VARCHAR(80) NOT NULL,
  conversion_factor INT NOT NULL,
  cost_usd DECIMAL(14,4) NOT NULL,
  pricing_mode ENUM('manual', 'formula') NOT NULL,
  margin_percent DECIMAL(5,2) NULL,
  price_usd DECIMAL(12,2) NULL,
  price_ves_snapshot DECIMAL(12,2) NULL,
  is_active BOOLEAN NOT NULL DEFAULT TRUE,
  PRIMARY KEY (id),
  UNIQUE KEY uq_presentation_product_name (product_code, name),
  UNIQUE KEY uq_presentation_product_factor (product_code, conversion_factor),
  UNIQUE KEY uq_presentation_id_product (id, product_code),
  KEY ix_presentation_product (product_code),
  CONSTRAINT fk_presentation_product FOREIGN KEY (product_code) REFERENCES productos(code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_presentation_factor_positive CHECK (conversion_factor >= 1),
  CONSTRAINT ck_presentation_cost_nonnegative CHECK (cost_usd >= 0),
  CONSTRAINT ck_presentation_price_nonnegative CHECK (price_usd IS NULL OR price_usd >= 0),
  CONSTRAINT ck_presentation_ves_nonnegative CHECK (price_ves_snapshot IS NULL OR price_ves_snapshot >= 0),
  CONSTRAINT ck_presentation_pricing_configuration CHECK (
    (pricing_mode = 'manual' AND price_usd IS NOT NULL AND margin_percent IS NULL) OR
    (pricing_mode = 'formula' AND price_usd IS NOT NULL AND margin_percent IS NOT NULL AND margin_percent >= 0)
  )
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS product_barcodes (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  barcode VARCHAR(80) NOT NULL,
  product_code VARCHAR(40) NOT NULL,
  presentation_id BIGINT UNSIGNED NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_product_barcode (barcode),
  KEY ix_product_barcode_product (product_code),
  CONSTRAINT fk_barcode_product FOREIGN KEY (product_code) REFERENCES productos(code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT fk_barcode_presentation_product FOREIGN KEY (presentation_id, product_code) REFERENCES product_presentations(id, product_code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_barcode_standard CHECK (barcode REGEXP '^[A-Za-z0-9]+$')
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS tasas_cambio (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  fecha DATE NOT NULL,
  tasa_usd_bs NUMERIC(14,4) NOT NULL,
  source ENUM('BCV_OFICIAL', 'MANUAL_AUDITADO') NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  creado_en DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY ix_rate_date_created (fecha, creado_en),
  CONSTRAINT fk_rates_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_rate_positive CHECK (tasa_usd_bs > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS exchange_rates (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  rate_date DATE NOT NULL,
  usd_to_ves DECIMAL(14,4) NOT NULL,
  source ENUM('bcv_api', 'manual_override') NOT NULL,
  status ENUM('active', 'blocked_drop') NOT NULL DEFAULT 'active',
  authorized_by BIGINT UNSIGNED NULL,
  observed_at DATETIME NOT NULL,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY ix_exchange_rate_date_created (rate_date, created_at),
  KEY ix_exchange_rate_status_date (status, rate_date),
  CONSTRAINT fk_exchange_rate_authorized_by FOREIGN KEY (authorized_by) REFERENCES usuarios(id) ON DELETE RESTRICT,
  CONSTRAINT ck_exchange_rate_positive CHECK (usd_to_ves > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS facturas (
  numero VARCHAR(30) NOT NULL,
  emitida_en DATETIME NOT NULL,
  cliente VARCHAR(150) NOT NULL,
  identificacion_cliente VARCHAR(40) NOT NULL DEFAULT '',
  telefono_cliente VARCHAR(50) NOT NULL DEFAULT '',
  fecha_limite_pago DATE NULL,
  subtotal_usd NUMERIC(12,2) NOT NULL,
  descuento_usd NUMERIC(12,2) NOT NULL DEFAULT 0,
  impuestos_usd NUMERIC(12,2) NOT NULL DEFAULT 0,
  total_usd NUMERIC(12,2) NOT NULL,
  total_bs NUMERIC(14,2) NOT NULL,
  tasa_usd_bs NUMERIC(14,4) NOT NULL,
  iva_usd DECIMAL(12,2) NOT NULL DEFAULT 0,
  igtf_usd DECIMAL(12,2) NOT NULL DEFAULT 0,
  estado ENUM('EMITIDA', 'ANULADA') NOT NULL DEFAULT 'EMITIDA',
  motivo_anulacion VARCHAR(300) NULL,
  anulada_en DATETIME NULL,
  llamada_pendiente BOOLEAN NOT NULL DEFAULT FALSE,
  llamada_realizada_en DATETIME NULL,
  llamada_realizada_por BIGINT UNSIGNED NULL,
  created_by BIGINT UNSIGNED NULL,
  voided_by BIGINT UNSIGNED NULL,
  PRIMARY KEY (numero),
  KEY ix_invoice_issue_status (emitida_en, estado),
  CONSTRAINT fk_invoice_creator FOREIGN KEY (created_by) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT fk_invoice_voider FOREIGN KEY (voided_by) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT fk_invoice_call_recorder FOREIGN KEY (llamada_realizada_por) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_invoice_total_nonnegative CHECK (total_usd >= 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS factura_items (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  factura_numero VARCHAR(30) NOT NULL,
  producto_codigo VARCHAR(40) NOT NULL,
  producto_nombre VARCHAR(120) NOT NULL,
  cantidad NUMERIC(14,4) NOT NULL,
  precio_unitario NUMERIC(14,4) NOT NULL,
  costo_unitario DECIMAL(14,4) NOT NULL,
  subtotal_usd NUMERIC(12,2) NOT NULL,
  impuesto_tipo ENUM('exento', 'iva') NOT NULL DEFAULT 'exento',
  impuesto_porcentaje NUMERIC(5,2) NOT NULL DEFAULT 0,
  impuesto_usd NUMERIC(12,2) NOT NULL DEFAULT 0,
  presentation_id BIGINT UNSIGNED NULL,
  presentation_quantity INT NULL,
  base_unit_delta INT NULL,
  exchange_rate_snapshot DECIMAL(14,4) NULL,
  PRIMARY KEY (id),
  KEY ix_invoice_items_number (factura_numero),
  CONSTRAINT fk_invoice_item_invoice FOREIGN KEY (factura_numero) REFERENCES facturas(numero) ON DELETE CASCADE,
  CONSTRAINT fk_invoice_item_product FOREIGN KEY (producto_codigo) REFERENCES productos(code) ON DELETE RESTRICT,
  CONSTRAINT fk_invoice_item_presentation_product FOREIGN KEY (presentation_id, producto_codigo) REFERENCES product_presentations(id, product_code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_invoice_item_quantity CHECK (cantidad > 0),
  CONSTRAINT ck_invoice_item_presentation_quantity CHECK (presentation_quantity IS NULL OR presentation_quantity > 0),
  CONSTRAINT ck_invoice_item_rate_positive CHECK (exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS factura_pagos (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  factura_numero VARCHAR(30) NOT NULL,
  metodo ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', 'Punto de Venta') NOT NULL,
  monto NUMERIC(14,2) NOT NULL,
  moneda ENUM('USD', 'VES') NOT NULL,
  equivalente_usd NUMERIC(12,2) NOT NULL,
  tasa_usd_bs NUMERIC(14,4) NOT NULL,
  referencia VARCHAR(80) NOT NULL DEFAULT '',
  fecha_pago DATETIME NOT NULL,
  estado_validacion ENUM('POR_VALIDAR', 'VALIDADO', 'RECHAZADO') NOT NULL DEFAULT 'VALIDADO',
  validado_por BIGINT UNSIGNED NULL,
  validado_en DATETIME NULL,
  creado_por BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  KEY ix_invoice_payment_number (factura_numero),
  KEY ix_invoice_payment_status_date (estado_validacion, fecha_pago),
  CONSTRAINT fk_invoice_payment_invoice FOREIGN KEY (factura_numero) REFERENCES facturas(numero) ON DELETE CASCADE,
  CONSTRAINT fk_invoice_payment_validator FOREIGN KEY (validado_por) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT fk_invoice_payment_creator FOREIGN KEY (creado_por) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_payment_equiv_nonnegative CHECK (equivalente_usd >= 0),
  CONSTRAINT ck_invoice_payment_amount_positive CHECK (monto > 0)
) ENGINE=InnoDB;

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
  CONSTRAINT fk_payment_reversal_payment FOREIGN KEY (pago_id) REFERENCES factura_pagos(id) ON DELETE RESTRICT,
  CONSTRAINT fk_payment_reversal_invoice FOREIGN KEY (factura_numero) REFERENCES facturas(numero) ON DELETE RESTRICT,
  CONSTRAINT fk_payment_reversal_creator FOREIGN KEY (creado_por) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_payment_reversal_amount_positive CHECK (monto > 0),
  CONSTRAINT ck_payment_reversal_equiv_positive CHECK (equivalente_usd > 0)
) ENGINE=InnoDB;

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
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS equipos_prestables (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  codigo VARCHAR(60) NOT NULL,
  nombre VARCHAR(150) NOT NULL,
  fabricante VARCHAR(150) NOT NULL DEFAULT '',
  tipo VARCHAR(60) NOT NULL DEFAULT 'Otros',
  modelo VARCHAR(150) NOT NULL DEFAULT '',
  numero_serie VARCHAR(100) NOT NULL DEFAULT '',
  serial_uc VARCHAR(100) NOT NULL DEFAULT '',
  numero_inventario VARCHAR(100) NOT NULL DEFAULT '',
  estado ENUM('Bueno', 'Dañado', 'Reparar', 'Desincorporar') NOT NULL DEFAULT 'Bueno',
  lugar VARCHAR(150) NOT NULL DEFAULT '',
  usuario_alternativo VARCHAR(150) NOT NULL DEFAULT '',
  referencia_cantidad VARCHAR(100) NOT NULL DEFAULT '',
  descripcion_tecnica TEXT NOT NULL,
  observaciones_estado VARCHAR(500) NOT NULL DEFAULT '',
  observaciones TEXT NOT NULL DEFAULT '',
  disponibilidad ENUM('DISPONIBLE', 'PRESTADO', 'EN REPARACIÓN', 'DESINCORPORADO') NOT NULL DEFAULT 'DISPONIBLE',
  creado_en DATETIME NOT NULL,
  actualizado_en DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_loan_equipment_code (codigo),
  KEY ix_loan_equipment_availability_name (disponibilidad, nombre),
  KEY ix_loan_equipment_state_location (estado, lugar),
  CONSTRAINT ck_loan_equipment_availability CHECK (
    disponibilidad IN ('DISPONIBLE', 'PRESTADO', 'EN REPARACIÓN', 'DESINCORPORADO')
  )
) ENGINE=InnoDB;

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
  CONSTRAINT fk_equipment_loan_equipment FOREIGN KEY (equipo_id) REFERENCES equipos_prestables(id) ON DELETE RESTRICT,
  CONSTRAINT fk_equipment_loan_deliverer FOREIGN KEY (entregado_por_id) REFERENCES usuarios(id) ON DELETE RESTRICT
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS compras (
  numero VARCHAR(30) NOT NULL,
  fecha DATETIME NOT NULL,
  proveedor VARCHAR(150) NOT NULL,
  total_usd NUMERIC(12,2) NOT NULL,
  total_bs NUMERIC(14,2) NOT NULL,
  tasa_usd_bs NUMERIC(14,4) NOT NULL,
  metodo_pago ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', 'Punto de Venta') NOT NULL,
  created_by BIGINT UNSIGNED NULL,
  PRIMARY KEY (numero),
  KEY ix_purchase_date (fecha),
  CONSTRAINT fk_purchase_creator FOREIGN KEY (created_by) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_purchase_total_usd_nonnegative CHECK (total_usd >= 0),
  CONSTRAINT ck_purchase_total_bs_nonnegative CHECK (total_bs >= 0),
  CONSTRAINT ck_purchase_rate_positive CHECK (tasa_usd_bs > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS compra_items (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  compra_numero VARCHAR(30) NOT NULL,
  producto_codigo VARCHAR(40) NOT NULL,
  producto_nombre VARCHAR(120) NOT NULL,
  cantidad NUMERIC(14,4) NOT NULL,
  costo_unitario DECIMAL(14,4) NOT NULL,
  subtotal_usd NUMERIC(12,2) NOT NULL,
  presentation_id BIGINT UNSIGNED NULL,
  presentation_quantity INT NULL,
  base_unit_delta INT NULL,
  exchange_rate_snapshot DECIMAL(14,4) NULL,
  PRIMARY KEY (id),
  KEY ix_purchase_items_number (compra_numero),
  CONSTRAINT fk_purchase_item_purchase FOREIGN KEY (compra_numero) REFERENCES compras(numero) ON DELETE CASCADE,
  CONSTRAINT fk_purchase_item_product FOREIGN KEY (producto_codigo) REFERENCES productos(code) ON DELETE RESTRICT,
  CONSTRAINT fk_purchase_item_presentation_product FOREIGN KEY (presentation_id, producto_codigo) REFERENCES product_presentations(id, product_code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_purchase_item_quantity CHECK (cantidad > 0),
  CONSTRAINT ck_purchase_item_presentation_quantity CHECK (presentation_quantity IS NULL OR presentation_quantity > 0),
  CONSTRAINT ck_purchase_item_rate_positive CHECK (exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS egresos (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  fecha DATETIME NOT NULL,
  concepto VARCHAR(150) NOT NULL,
  categoria VARCHAR(60) NOT NULL,
  monto_usd NUMERIC(12,2) NOT NULL,
  metodo_pago ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', 'Punto de Venta') NOT NULL,
  tasa_usd_bs NUMERIC(14,4) NOT NULL,
  created_by BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  KEY ix_expense_date (fecha),
  CONSTRAINT fk_expense_creator FOREIGN KEY (created_by) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT ck_expense_amount_positive CHECK (monto_usd > 0),
  CONSTRAINT ck_expense_rate_positive CHECK (tasa_usd_bs > 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS movimientos_inventario (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  producto_codigo VARCHAR(40) NOT NULL,
  tipo ENUM('APERTURA', 'COMPRA', 'VENTA', 'MERMA', 'AJUSTE', 'ANULACION', 'DESGLOSE') NOT NULL,
  cantidad NUMERIC(14,4) NOT NULL,
  costo_unitario DECIMAL(14,4) NOT NULL,
  referencia VARCHAR(60) NOT NULL,
  motivo VARCHAR(300) NOT NULL DEFAULT '',
  ocurrido_en DATETIME NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  presentation_id BIGINT UNSIGNED NULL,
  presentation_quantity INT NULL,
  base_unit_delta INT NULL,
  exchange_rate_snapshot DECIMAL(14,4) NULL,
  amount_usd_snapshot DECIMAL(12,2) NULL,
  amount_ves_snapshot DECIMAL(12,2) NULL,
  PRIMARY KEY (id),
  KEY ix_inventory_product_date (producto_codigo, ocurrido_en, id),
  KEY ix_inventory_date (ocurrido_en),
  KEY ix_inventory_presentation_date (presentation_id, ocurrido_en),
  CONSTRAINT fk_inventory_product FOREIGN KEY (producto_codigo) REFERENCES productos(code) ON DELETE RESTRICT,
  CONSTRAINT fk_inventory_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT fk_movement_presentation_product FOREIGN KEY (presentation_id, producto_codigo) REFERENCES product_presentations(id, product_code) ON DELETE RESTRICT ON UPDATE CASCADE,
  CONSTRAINT ck_inventory_movement_nonzero CHECK (cantidad <> 0),
  CONSTRAINT ck_movement_presentation_quantity_positive CHECK (presentation_quantity IS NULL OR presentation_quantity > 0),
  CONSTRAINT ck_movement_rate_positive CHECK (exchange_rate_snapshot IS NULL OR exchange_rate_snapshot > 0),
  CONSTRAINT ck_movement_usd_nonnegative CHECK (amount_usd_snapshot IS NULL OR amount_usd_snapshot >= 0),
  CONSTRAINT ck_movement_ves_nonnegative CHECK (amount_ves_snapshot IS NULL OR amount_ves_snapshot >= 0)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS import_batches (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  filename VARCHAR(255) NOT NULL,
  status ENUM('preview', 'ready', 'applied', 'failed') NOT NULL DEFAULT 'preview',
  created_by BIGINT UNSIGNED NULL,
  created_at DATETIME NOT NULL,
  applied_at DATETIME NULL,
  PRIMARY KEY (id),
  KEY ix_import_batch_status_created (status, created_at),
  CONSTRAINT fk_import_batch_user FOREIGN KEY (created_by) REFERENCES usuarios(id) ON DELETE SET NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS import_batch_rows (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  batch_id BIGINT UNSIGNED NOT NULL,
  `row_number` INT NOT NULL,
  source_data JSON NOT NULL,
  errors JSON NOT NULL,
  is_valid BOOLEAN NOT NULL DEFAULT FALSE,
  PRIMARY KEY (id),
  UNIQUE KEY uq_import_batch_row_number (batch_id, `row_number`),
  KEY ix_import_batch_row_valid (batch_id, is_valid),
  CONSTRAINT fk_import_row_batch FOREIGN KEY (batch_id) REFERENCES import_batches(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS empresa (
  id INT NOT NULL,
  nombre VARCHAR(160) NOT NULL,
  rif VARCHAR(30) NOT NULL DEFAULT '',
  direccion VARCHAR(250) NOT NULL DEFAULT '',
  telefono VARCHAR(50) NOT NULL DEFAULT '',
  email VARCHAR(254) NOT NULL DEFAULT '',
  mensaje_ticket VARCHAR(250) NOT NULL DEFAULT '',
  datos_pago JSON NOT NULL,
  igtf_porcentaje NUMERIC(5,2) NOT NULL DEFAULT 0,
  actualizado_en DATETIME NOT NULL,
  PRIMARY KEY (id),
  CONSTRAINT ck_company_singleton CHECK (id = 1)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS cierres_caja (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  numero VARCHAR(40) NOT NULL,
  periodo_inicio DATETIME NOT NULL,
  periodo_fin DATETIME NULL,
  estado ENUM('BORRADOR', 'CONFIRMADO') NOT NULL DEFAULT 'BORRADOR',
  fondo_usd NUMERIC(12,2) NOT NULL DEFAULT 0,
  fondo_bs NUMERIC(14,2) NOT NULL DEFAULT 0,
  observaciones VARCHAR(500) NOT NULL DEFAULT '',
  created_by BIGINT UNSIGNED NULL,
  confirmed_by BIGINT UNSIGNED NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cash_number (numero),
  UNIQUE KEY uq_cash_period_start (periodo_inicio),
  KEY ix_cash_status_end (estado, periodo_fin),
  CONSTRAINT fk_cash_creator FOREIGN KEY (created_by) REFERENCES usuarios(id) ON DELETE SET NULL,
  CONSTRAINT fk_cash_confirmer FOREIGN KEY (confirmed_by) REFERENCES usuarios(id) ON DELETE SET NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS cierre_caja_conteos (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  cierre_id BIGINT UNSIGNED NOT NULL,
  metodo ENUM('Efectivo USD', 'Efectivo Bs', 'Pago Móvil', 'Transferencia', 'Punto de Venta') NOT NULL,
  moneda ENUM('USD', 'VES') NOT NULL,
  esperado NUMERIC(14,2) NOT NULL,
  contado NUMERIC(14,2) NOT NULL,
  diferencia NUMERIC(14,2) NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_cash_count_method (cierre_id, metodo),
  CONSTRAINT fk_cash_count_closing FOREIGN KEY (cierre_id) REFERENCES cierres_caja(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS auditoria (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ocurrido_en DATETIME NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  usuario VARCHAR(80) NOT NULL,
  rol VARCHAR(20) NOT NULL,
  modulo VARCHAR(40) NOT NULL,
  accion VARCHAR(80) NOT NULL,
  detalle VARCHAR(1000) NOT NULL DEFAULT '',
  ip VARCHAR(45) NOT NULL DEFAULT '',
  PRIMARY KEY (id),
  KEY ix_audit_occurred (ocurrido_en),
  CONSTRAINT fk_audit_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE SET NULL
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS sesiones_app (
  sid VARCHAR(64) NOT NULL,
  data JSON NOT NULL,
  expires_at DATETIME NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  PRIMARY KEY (sid),
  KEY ix_server_session_expiry (expires_at),
  KEY ix_server_session_user_id (user_id),
  CONSTRAINT fk_server_session_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS secuencias (
  name VARCHAR(20) NOT NULL,
  value BIGINT NOT NULL DEFAULT 0,
  PRIMARY KEY (name)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS login_attempts (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ip_address VARCHAR(45) NOT NULL,
  identifier VARCHAR(254) NOT NULL,
  failed_count INT NOT NULL DEFAULT 0,
  blocked_until DATETIME NULL,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  KEY ix_login_attempts_ip_identifier (ip_address, identifier)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS password_reset_tokens (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  user_id BIGINT UNSIGNED NOT NULL,
  token_hash CHAR(64) NOT NULL,
  expires_at DATETIME NOT NULL,
  used BOOLEAN NOT NULL DEFAULT FALSE,
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_reset_token_hash (token_hash),
  KEY ix_password_reset_user (user_id),
  CONSTRAINT fk_reset_user FOREIGN KEY (user_id) REFERENCES usuarios(id) ON DELETE CASCADE
) ENGINE=InnoDB;

DELIMITER //
CREATE TRIGGER IF NOT EXISTS usuarios_no_delete
BEFORE DELETE ON usuarios FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Las cuentas se desactivan; no se eliminan de la base de datos';
END//
CREATE TRIGGER IF NOT EXISTS auditoria_no_update
BEFORE UPDATE ON auditoria FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La bitácora de auditoría es append-only';
END//
CREATE TRIGGER IF NOT EXISTS auditoria_no_delete
BEFORE DELETE ON auditoria FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'La bitácora de auditoría es append-only';
END//
CREATE TRIGGER IF NOT EXISTS inventory_movement_no_update
BEFORE UPDATE ON movimientos_inventario FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El Kardex es inmutable; registra un movimiento compensatorio';
END//
CREATE TRIGGER IF NOT EXISTS inventory_movement_no_delete
BEFORE DELETE ON movimientos_inventario FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'El Kardex es inmutable; no se pueden eliminar movimientos';
END//
CREATE TRIGGER IF NOT EXISTS cierre_confirmado_no_update
BEFORE UPDATE ON cierres_caja FOR EACH ROW
BEGIN
  IF OLD.estado = 'CONFIRMADO' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un cierre confirmado es inmutable';
  END IF;
END//
CREATE TRIGGER IF NOT EXISTS cierre_confirmado_no_delete
BEFORE DELETE ON cierres_caja FOR EACH ROW
BEGIN
  IF OLD.estado = 'CONFIRMADO' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un cierre confirmado es inmutable';
  END IF;
END//
CREATE TRIGGER IF NOT EXISTS invoice_payment_reversal_no_update
BEFORE UPDATE ON factura_pagos_reversos FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un reverso de pago es inmutable';
END//
CREATE TRIGGER IF NOT EXISTS invoice_payment_reversal_no_delete
BEFORE DELETE ON factura_pagos_reversos FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un reverso de pago no se puede eliminar';
END//
CREATE TRIGGER IF NOT EXISTS invoice_payment_refund_no_update
BEFORE UPDATE ON factura_pagos_reembolsos FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un registro de reembolso es inmutable';
END//
CREATE TRIGGER IF NOT EXISTS invoice_payment_refund_no_delete
BEFORE DELETE ON factura_pagos_reembolsos FOR EACH ROW
BEGIN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Un registro de reembolso no se puede eliminar';
END//
CREATE TRIGGER IF NOT EXISTS conteo_cierre_no_insert_confirmado
BEFORE INSERT ON cierre_caja_conteos FOR EACH ROW
BEGIN
  IF (SELECT estado FROM cierres_caja WHERE id = NEW.cierre_id) = 'CONFIRMADO' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'No se pueden agregar conteos a un cierre confirmado';
  END IF;
END//
CREATE TRIGGER IF NOT EXISTS conteo_cierre_no_update_confirmado
BEFORE UPDATE ON cierre_caja_conteos FOR EACH ROW
BEGIN
  IF (SELECT estado FROM cierres_caja WHERE id = OLD.cierre_id) = 'CONFIRMADO' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'No se pueden modificar conteos de un cierre confirmado';
  END IF;
END//
CREATE TRIGGER IF NOT EXISTS conteo_cierre_no_delete_confirmado
BEFORE DELETE ON cierre_caja_conteos FOR EACH ROW
BEGIN
  IF (SELECT estado FROM cierres_caja WHERE id = OLD.cierre_id) = 'CONFIRMADO' THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'No se pueden eliminar conteos de un cierre confirmado';
  END IF;
END//
DELIMITER ;
