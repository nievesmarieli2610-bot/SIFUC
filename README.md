# Fundaprofaces v3

Sistema web interno para ventas, inventario, pagos, préstamos de equipos,
operaciones de caja y reportes de Fundaprofaces. Usa Flask, Jinja2,
JavaScript y MySQL 8.

## Contenido

- [Qué hace el sistema](#qué-hace-el-sistema)
- [Roles y permisos](#roles-y-permisos)
- [Puesta en marcha](#puesta-en-marcha)
- [Pruebas](#pruebas)
- [Arquitectura y datos](#arquitectura-y-datos)
- [Seguridad y límites conocidos](#seguridad-y-límites-conocidos)

## Qué hace el sistema

### Acceso, usuarios y permisos

- Autentica usuarios mediante correo o nombre de usuario y contraseña
  almacenada como hash.
- Administra sesiones del lado del servidor, rotación del identificador al
  iniciar sesión y expiración por inactividad (15 minutos).
- Obliga a cambiar la contraseña inicial.
- Permite a root crear, editar, desactivar y eliminar lógicamente cuentas
  admin, y asignar permisos por módulo.
- Registra eventos relevantes en una bitácora de auditoría.
- Ofrece recuperación de contraseña mediante enlace de un solo uso enviado por
  correo. Este flujo requiere SMTP con STARTTLS y un dominio público HTTPS
  configurado; no muestra el token en la pantalla.

### Ventas, pagos y comprobantes

- Emite comprobantes internos, no fiscales, desde el punto de venta y
  descuenta productos del inventario de venta. No calcula IVA/IGTF ni solicita
  RIF del emisor o identificación fiscal del comprador.
- Admite varios métodos de pago y pagos parciales/abonos.
- Los pagos Pago Móvil requieren referencia y quedan `POR_VALIDAR`; un admin
  puede validarlos o rechazarlos.
- Solo pagos validados reducen el saldo pendiente.
- Después de validar un Pago Móvil, agrega el comprobante al seguimiento de
  llamadas. Un operador puede registrar que contactó al comprador.
- Permite anular un comprobante con motivo; la anulación deja registro y restaura
  las existencias correspondientes. Los pagos validados permanecen en el
  historial y reciben reversos pendientes. Un admin con permiso de caja registra
  la fecha y referencia después de realizar el reembolso; solo entonces se
  contabiliza como egreso en caja y contabilidad. El sistema deja el dinero al
  operador para transferir manualmente; no realiza pagos automáticos.
- Presenta el comprobante en formato ticket con comprador, artículos, pagos,
  abonos, saldo, tasa usada y estado.

Rutas de usuario: `/pos`, `/pagos/seguimiento` y `/ticket/<número>`. El ticket
indica que es un comprobante de pago no fiscal y no sustituye un documento
fiscal.

### Productos e inventario de venta

- Crea, edita y archiva productos; mantiene código, categoría, unidad, costo,
  precio, existencia y mínimo.
- Registra movimientos de apertura, ventas, compras, ajustes y mermas.
- Presenta el Kardex y permite consultar movimientos.
- Admite importación de CSV/XLSX con vista previa, validación de filas y
  confirmación del lote.
- Permite asociar códigos de barras al producto base.
- Los servicios y endpoints también contemplan proveedores, presentaciones y
  códigos de barras adicionales.

Rutas de usuario: `/productos`, `/kardex` e `/importaciones`.

### Préstamos de equipos (inventario separado)

- Mantiene un inventario prestable independiente de los productos vendidos.
- Registra equipos con código único, nombre, detalles técnicos y observaciones
  de estado.
- El código puede escanearse con un lector USB/Bluetooth que funcione como
  teclado o escribirse manualmente. El formulario del préstamo solo permite
  seleccionar equipos disponibles.
- Registra receptor, identificación, teléfono/departamento, fecha, condición,
  responsable autenticado que entrega y fecha prevista de devolución.
- Actualiza disponibilidad entre `DISPONIBLE` y `PRESTADO`.
- Registra la devolución y la condición del equipo; el equipo vuelve a estar
  disponible.
- Genera una constancia formal de entrega en hoja Carta/A4, separada del ticket
  de venta. Incluye espacio para firma manuscrita y permite guardar la firma
  digital de quien entrega.
- La firma digital del receptor no se acepta porque el sistema no tiene una
  verificación independiente de su identidad/consentimiento; puede firmar en
  el espacio reservado de la constancia impresa.
- Conserva historial, fechas y snapshots del equipo asociado a cada préstamo.

Rutas de usuario: `/prestamos` y `/prestamos/<id>/constancia`.

### Reportes

La sección **Reportes** (`/reporte`) presenta una vista previa filtrable por
fecha y ofrece impresión y descarga en PDF y Excel (`.xlsx`). Incluye:

1. **Operaciones y comprobantes:** ventas, comprobantes, compras, gastos, métricas y tasas
   registradas durante el rango.
2. **Inventario a fecha de corte:** existencias calculadas a la fecha final,
   valorización y movimientos de productos en el período. La conversión a
   bolívares usa una tasa registrada exactamente para esa fecha; no extrapola
   tasas de otros días.
3. **Movimientos de equipos prestables:** cada salida por préstamo y cada
   entrada por devolución, con equipo, código, número de préstamo, receptor,
   responsable y condición. El filtro utiliza fechas locales de negocio. La
   vista previa se puede revisar antes de imprimir o descargar PDF/Excel.

Las rutas para la vista imprimible y descarga son
`/reporte/impresion` y `/reporte/descargar/<pdf|xlsx>`.

### Compras, gastos y caja

- **Compras (`/compras`):** registra proveedor como texto, producto, cantidad
  recibida, costo, método de pago y tasa; actualiza stock y Kardex.
- **Gastos (`/gastos`):** registra egresos y mermas. Una merma afecta
  existencias; un egreso operativo no las modifica.
- **Caja (`/caja`):** consulta los montos esperados, guarda borrador, captura
  conteos por método/moneda y confirma el cierre. Los cierres confirmados se
  conservan en historial y su acta se descarga en PDF o Excel.

### Tasas de cambio e información institucional

- Consulta/sincroniza la tasa BCV y conserva fuente y fecha del dato.
- Admite tasa manual de hoy según rol y registra el cambio en auditoría.
- Bloquea cálculos automáticos ante una caída detectada hasta que root autorice
  una tasa operativa manual.
- Guarda nombre, dirección, teléfono, correo, texto del ticket y destinos de
  pago.

## Roles y permisos

El sistema tiene dos roles:

- **Root:** supervisa, administra usuarios/permisos, datos institucionales y
  auditoría. Puede consultar las pantallas, pero no realizar escrituras
  operativas que están reservadas a admins.
- **Admin:** ejecuta operaciones solo en los módulos que root le habilite.

Permisos configurables: `facturacion`, `productos`, `prestamos`, `compras`,
`egresos`, `caja` y `reportes`. El menú y las rutas verifican permisos; si un
enlace no aparece, revisa la cuenta y sus permisos en **Usuarios y permisos**.

## Puesta en marcha

### Requisitos

- Docker y Docker Compose.
- Puerto `5000` disponible (o un puerto configurado en `APP_PORT`).

### Desarrollo local

Desde la raíz del repositorio:

```bash
cp .env.example .env
```

Edita `.env` con valores locales. No publiques ni incluyas `.env` en Git. En
una instalación nueva, crea el volumen externo persistente y arranca los
servicios:

```bash
docker volume create fundaprofaces-v3-mysql-data
docker compose --env-file .env -f backend/docker-compose.yml up -d db
docker compose --env-file .env -f backend/docker-compose.yml exec db mysql -uroot -p
# Crea aquí los usuarios DML y DDL indicados en "Privilegios de base de datos".
docker compose --env-file .env -f backend/docker-compose.yml run --build --rm migrate
docker compose --env-file .env -f backend/docker-compose.yml up --build -d app
docker compose --env-file .env -f backend/docker-compose.yml exec app python seed.py
docker compose --env-file .env -f backend/docker-compose.yml ps
```

La base de datos carga `database/schema.sql` al inicializar un volumen nuevo.
Antes de ejecutar migraciones o iniciar la aplicación, crea los usuarios de
MySQL descritos en **Privilegios de base de datos**. `migrate` usa el usuario
DDL temporal; `app` y `seed.py` usan el usuario DML. `migrate.py` aplica las
migraciones a bases existentes y `seed.py` crea
únicamente las cuentas root/admin, la ficha institucional y las secuencias
necesarias. No carga productos, ventas ni registros de prueba. El seed no
sobrescribe cuentas ni datos ya existentes.

En local abre `http://localhost:5000`. En Codespaces, reenvía el puerto **5000**
desde la pestaña **Ports** y abre el enlace privado generado por VS Code.
Credenciales iniciales:

Configura `BOOTSTRAP_ROOT_PASSWORD` y `BOOTSTRAP_ADMIN_PASSWORD` en `.env`
antes de ejecutar `seed.py`. Deben tener al menos 12 caracteres y no pueden ser
contraseñas conocidas o demasiado simples. Los usuarios iniciales usan los
nombres configurados (`root` y `admin` por defecto).

El sistema obliga a cambiar las contraseñas iniciales al primer acceso.

Si levantaste el perfil privado de producción y necesitas probarlo desde un
navegador local, agrega temporalmente el override de pruebas locales:

```bash
docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml -f backend/docker-compose.local-test.yml up -d app
```

Abre `http://localhost:5000` o, en Codespaces, reenvía el puerto 5000 desde
**Ports** y usa el enlace privado. Este override permite cookies HTTP y publica
el puerto solo en loopback: úsalo exclusivamente para pruebas locales, nunca
para entregar o desplegar el sistema. Para volver al perfil privado, ejecuta:

```bash
docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml up -d app
```

### Producción privada

El perfil de producción requiere TLS delante de la aplicación. Hasta configurar
un proxy HTTPS confiable, publica el servicio solo en loopback: no será
accesible desde otros equipos. No uses el Compose base sin el override de
producción en un servidor público: ese perfil es para desarrollo y publica
HTTP en todas las interfaces.

1. Copia `.env.example` a `.env`. Genera valores independientes para `SECRET_KEY`,
   `MYSQL_ROOT_PASSWORD`, la contraseña de cada URL de base de datos,
   `BOOTSTRAP_ROOT_PASSWORD` y
   `BOOTSTRAP_ADMIN_PASSWORD` (por ejemplo, `openssl rand -hex 32`). Usa el
   valor de `DATABASE_URL` para el usuario DML y `MIGRATION_DATABASE_URL` para
   el usuario DDL; al usar hexadecimal no requieren escape URL. No reutilices
   contraseñas entre servicios o cuentas.
2. Conserva `COOKIE_SECURE=true`, `ALLOW_INSECURE_HTTP=false` y completa los
   datos institucionales. Cambia `PUBLIC_BASE_URL` al dominio HTTPS real cuando
   exista. Protege `.env` con permisos restrictivos y fuera de Git.
3. En una instalación nueva, crea el volumen persistente y levanta ambos
   archivos Compose:

   ```bash
   docker volume create fundaprofaces-v3-mysql-data
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml up -d db
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml exec db mysql -uroot -p
   # Crea aquí los usuarios DML y DDL indicados en "Privilegios de base de datos".
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml run --build --rm migrate
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml up --build -d app
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml exec app python seed.py
   docker compose --env-file .env -f backend/docker-compose.yml -f backend/docker-compose.prod.yml ps
   ```

La aplicación y MySQL no publican puertos en el host. Por tanto, el sistema
queda inaccesible desde el navegador hasta que añadas un proxy TLS conectado a
la red Docker del Compose y configurado para reenviar a `app:5000`. El proxy
debe limitar/sobrescribir los encabezados reenviados; entonces configura
`TRUST_PROXY=true` y el número exacto de proxies confiables. No habilites HSTS
hasta confirmar que HTTPS funciona en todo el dominio. No agregues una
publicación de puerto directa de la aplicación en el servidor.

El repositorio incluye un proxy Caddy listo para usar:

```bash
# Configure primero TLS_DOMAIN y PUBLIC_BASE_URL con el dominio real.
docker compose --env-file .env \
  -f backend/docker-compose.yml \
  -f backend/docker-compose.prod.yml \
  -f backend/docker-compose.proxy.yml up --build -d
```

Caddy obtiene y renueva automáticamente el certificado TLS, redirige HTTP a
HTTPS y reenvía el tráfico a `app:5000`. El dominio debe apuntar al servidor
antes del arranque y los puertos `80` y `443` deben estar publicados y permitidos
por el firewall. Para un dominio real configura `TLS_DOMAIN=app.tudominio.org`
y `PUBLIC_BASE_URL=https://app.tudominio.org`.

Programa copias de seguridad regulares de MySQL, almacénalas cifradas fuera del
servidor y prueba la restauración antes de producción. No consideres completo
el despliegue hasta verificar la restauración y la recuperación del servicio.

### Copias de seguridad automáticas

El perfil de producción incluye el servicio `backup`. Crea un respaldo
inmediatamente al iniciar y después según `BACKUP_INTERVAL_SECONDS`:

```bash
docker compose --env-file .env \
  -f backend/docker-compose.yml \
  -f backend/docker-compose.prod.yml \
  -f backend/docker-compose.proxy.yml up --build -d

docker compose --env-file .env \
  -f backend/docker-compose.yml \
  -f backend/docker-compose.prod.yml \
  -f backend/docker-compose.proxy.yml exec backup ls -lh /backups
```

Los archivos terminados en `.sql.gz.enc` usan AES-256-CBC con PBKDF2 y se
conservan en el volumen Docker `fundaprofaces_backups` durante
`BACKUP_RETENTION_DAYS`.

Genera una clave nueva con `openssl rand -hex 32`, asigna el resultado a
`BACKUP_ENCRYPTION_KEY` en `.env` y no uses el valor de `.env.example`.

Para restaurar un respaldo ejecuta:

```bash
docker compose --env-file .env \
  -f backend/docker-compose.yml \
  -f backend/docker-compose.prod.yml \
  -f backend/docker-compose.proxy.yml exec backup \
  fundaprofaces-restore /backups/fundaprofaces-YYYYMMDDTHHMMSSZ.sql.gz.enc
```

Guarda `BACKUP_ENCRYPTION_KEY` fuera del servidor y nunca la incluyas en el
repositorio. El volumen protege contra errores accidentales, pero no reemplaza
una copia externa: sincroniza periódicamente el volumen hacia almacenamiento
fuera del servidor y prueba una restauración completa.

Comandos útiles:

```bash
docker compose --env-file .env -f backend/docker-compose.yml logs -f app
docker compose --env-file .env -f backend/docker-compose.yml restart app
docker compose --env-file .env -f backend/docker-compose.yml down
```

La base persiste en el volumen `fundaprofaces-v3-mysql-data`. No uses
`docker compose down -v` ni elimines ese volumen salvo que quieras borrar
intencionalmente la base de datos.

### Configuración opcional

- **Pago Móvil inicial:** `COMPANY_*` define los datos institucionales;
  destinos de pago adicionales pueden configurarse desde **Empresa**.
- **Recuperación de contraseña:** configura `PUBLIC_BASE_URL` con el dominio
  HTTPS real y `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD` y
  `SMTP_FROM`. El envío usa STARTTLS. Sin estos valores, la aplicación no
  entrega el enlace y muestra una respuesta genérica.
- **Seguridad de cookies:** activa `COOKIE_SECURE=true` al servir el sistema
  por HTTPS. Para desarrollo local HTTP, déjalo en `false`.
- **Proxy TLS opcional:** detrás de Nginx/Caddy, configura el proxy para
  sobrescribir `X-Forwarded-*`, establece `TRUST_PROXY=true`,
  `TRUST_PROXY_HOPS=1` (o el número real de proxies confiables) y
  `COOKIE_SECURE=true`. No habilites `TRUST_PROXY` si el servicio puede
  recibir encabezados reenviados directamente de clientes.
- **Zona horaria:** `TIMEZONE` tiene como valor predeterminado
  `America/Caracas`.

## Pruebas

Las pruebas de integración usan una base MySQL temporal, independiente de los
datos del sistema:

```bash
docker compose --env-file .env -f backend/docker-compose.yml --profile testing up -d test-db
cd backend
pip install -r requirements-dev.txt
TEST_DATABASE_URL='mysql+pymysql://fundaprofaces_test:test_only_password@127.0.0.1:3307/fundaprofaces_v3_test?charset=utf8mb4' pytest -q
cd ..
docker compose --env-file .env -f backend/docker-compose.yml --profile testing stop test-db
```

Las pruebas verifican autenticación, permisos, ventas, pagos, préstamos,
devoluciones, firma, reportes, descargas, importaciones y validaciones.
`test-db` usa almacenamiento temporal y no debe apuntar a la base real.

## Arquitectura y datos

```text
backend/app/blueprints/   Rutas HTML, API JSON y administración
backend/app/models/       Modelos ORM y relaciones
backend/app/services/     Reglas de negocio, transacciones y exportación
frontend/templates/       Vistas HTML/Jinja y documentos imprimibles
frontend/static/js/       Interacción del navegador
frontend/static/css/      Estilos del panel e impresión
database/schema.sql       Esquema inicial MySQL
backend/migrate.py        Migraciones incrementales
backend/tests/            Pruebas
```

Relaciones centrales:

```text
usuarios 1 ── N facturas
facturas 1 ── N factura_items
facturas 1 ── N factura_pagos
factura_pagos 1 ── 0..1 factura_pagos_reversos
factura_pagos_reversos 1 ── 0..1 factura_pagos_reembolsos
productos 1 ── N factura_items
productos 1 ── N movimientos_inventario
proveedores N ── M productos (productos_proveedor)
equipos_prestables 1 ── N prestamos_equipos
usuarios 1 ── N prestamos_equipos (responsable que entrega)
usuarios 1 ── N usuarios_permisos
cierres_caja 1 ── N cierre_caja_conteos
import_batches 1 ── N import_batch_rows
```

El inventario de equipos prestables no se mezcla con `productos`: prestar o
devolver equipos no cambia el stock de venta. El esquema está en
[`database/schema.sql`](./database/schema.sql); los modelos, en
[`backend/app/models/__init__.py`](./backend/app/models/__init__.py).

## Seguridad y límites conocidos

### Controles implementados

- CSRF en formularios y operaciones mutables, con recuperación automática a
  inicio de sesión si falta o vence el token.
- Autenticación mediante contraseñas almacenadas como hash.
- Sesiones del lado del servidor, expiración por inactividad, rotación al
  iniciar sesión y revocación al cambiar/restablecer contraseñas.
- Autorización verificada en backend; root no puede ejecutar operaciones
  administrativas de negocio reservadas a admin.
- La sincronización global de la tasa BCV está restringida a root.
- Consultas mediante SQLAlchemy y escape de contenido en plantillas/PDF.
- Exportaciones XLSX neutralizan prefijos que podrían interpretarse como
  fórmulas.
- Dependencias fijadas a versiones exactas y validadas mediante hashes SHA-256
  para AMD64 y ARM64; Docker exige `--require-hashes`.
- Cookies `HttpOnly`, `SameSite=Lax`, `Secure` en HTTPS y encabezados CSP,
  HSTS, X-Frame-Options, nosniff y Referrer-Policy.
- Caddy proporciona HTTPS, redirección HTTP→HTTPS y encabezados de proxy
  explícitos. `TRUST_PROXY` debe activarse solo detrás de ese proxy confiable.
- `.env` está ignorado por Git. El repositorio conserva únicamente
  `.env.example`, con placeholders y sin secretos reales.
- El sistema registra eventos de auditoría para acciones relevantes.

### Requisitos de despliegue seguro

- Separa el usuario de migraciones del usuario de aplicación. El primero se usa
  únicamente en el servicio efímero `migrate` y requiere DDL; el usuario de
  `DATABASE_URL` debe tener solo `SELECT, INSERT, UPDATE, DELETE`. No asignes
  privilegios DDL al usuario de aplicación ni reutilices credenciales.
- Crea las cuentas una vez como administrador de MySQL (sustituye los nombres
  de base y contraseñas por los de `.env`):

  ```sql
  CREATE USER 'fundaprofaces_app'@'%' IDENTIFIED BY '<app-password>';
  GRANT SELECT, INSERT, UPDATE, DELETE ON fundaprofaces_v3.* TO 'fundaprofaces_app'@'%';
  CREATE USER 'fundaprofaces_migrator'@'%' IDENTIFIED BY '<migration-password>';
  GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, DROP, INDEX, REFERENCES, TRIGGER
    ON fundaprofaces_v3.* TO 'fundaprofaces_migrator'@'%';
  ```

  El usuario de aplicación no se crea con privilegios amplios automáticamente.
  `schema.sql` se carga por la inicialización de MySQL; las bases existentes se
  actualizan ejecutando el servicio `migrate` con `MIGRATION_DATABASE_URL`.
- Usa HTTPS y `COOKIE_SECURE=true` en producción. No publiques directamente el
  puerto `5000` ni MySQL.
- Usa `TLS_DOMAIN` y `PUBLIC_BASE_URL` con el dominio real antes de exponer el
  servicio.
- Genera secretos independientes para `SECRET_KEY`, MySQL y las cuentas
  iniciales; no reutilices contraseñas.
- Protege `.env` con permisos restrictivos y conserva una copia fuera del
  repositorio.
- Mantén el proxy y el firewall configurados para sobrescribir
  `X-Forwarded-*`. No habilites `TRUST_PROXY` si clientes pueden llegar
  directamente a Flask.
- Programa respaldos cifrados externos y prueba restauraciones completas.
- Para un equipo local sin dominio, `https://localhost` usa el certificado
  local de Caddy; el navegador puede solicitar aprobación. Para acceso desde
  otros equipos, usa un dominio y certificado confiable.

### Limitaciones

- La recuperación necesita SMTP real con STARTTLS y dominio HTTPS; el código
  no incluye un proveedor de correo.
- El receptor puede firmar en el espacio de la constancia impresa; el sistema
  no verifica digitalmente su identidad o consentimiento.
- Los tickets y constancias son documentos internos. El proyecto no integra
  procesador de pagos ni genera documentos fiscales. Los comprobantes de pago
  son registros internos y no sustituyen una factura fiscal.
- No existe una ficha maestra de clientes; se conserva la información del
  comprador en las ventas y la del receptor en los préstamos.
- Proveedores, presentaciones y códigos de barras adicionales tienen modelos
  y endpoints, pero no un flujo completo de administración visual.
- El selector de período de Compras todavía no filtra por fecha.
- Este documento consolida la guía de operación, arquitectura, módulos,
  seguridad, pruebas y limitaciones. No existen informes auxiliares adicionales
  para la versión activa.
