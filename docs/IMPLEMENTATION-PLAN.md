# Plan de implementación

La implementación sigue seis fases secuenciales. Cada fase entrega algo utilizable y verificable antes de pasar a la siguiente. Toda fase respeta el mapa de capas de `docs/ARCHITECTURE.md` y el esquema de `docs/ERD.md`.

El orden obedece a una regla: primero el almacén y la interfaz mínima, después las entradas de datos, luego la valoración y por último el cálculo fiscal. No se calculan eventos fiscales sobre datos cuya procedencia no esté registrada y auditada.

Correspondencia con el árbol presente: las rutas de diseño `src/presentation`, `src/application`, `src/domain`, `src/infrastructure` y `src/platform` se materializan en `src/crypto_manager/{ui,operations,reconciliation,taxation,documents,backup,reports,repositories,database,models,banking,blockchain,config}`, las migraciones Alembic viven en `migrations/` y el cuaderno de arranque en `notebooks/dashboard.ipynb`. El mapa vigente está en `docs/ARCHITECTURE.md`.

## Fase 1 — Fundación y notebook funcional

**Objetivo.** Dejar un entorno local instalable, un esquema SQLite versionado con Alembic, la frontera de capas verificable y un cuaderno JupyterLab que arranca, escribe y lee datos reales.

**Entregables, en orden**

1. `pyproject.toml` con Python `>=3.12`, dependencias de `docs/DEPENDENCIES.md`, sección `[tool.importlinter]` y configuración de `pytest`.
2. `src/crypto_manager/config/settings.py` y `logging.py` (rutas locales, token desde entorno, RPC configurables, redacción de secretos).
3. Catálogo de errores con `kind` y validaciones `Decimal` en `src/crypto_manager/operations/` y `src/crypto_manager/models/types.py`.
4. Modelos SQLAlchemy 2.x de las 17 tablas en `src/crypto_manager/models/entities.py` y migración inicial Alembic en `migrations/`.
5. Repositorios de `operations`, `audit_log` y catálogos base en `src/crypto_manager/repositories/`.
6. Servicios `OperationService`, `AccountingService` y `CashService` en `src/crypto_manager/operations/service.py`, con esquemas Pydantic.
7. `src/crypto_manager/ui/dashboard.py` con formulario y tabla ipywidgets; `notebooks/dashboard.ipynb` como raíz de composición.

**Criterios de aceptación**

- `uv sync` (o `pip install -e ".[dev]"`) instala el proyecto sin cuentas ni claves externas.
- `alembic upgrade head` crea las 17 tablas con FKs, índices y constraints únicas de `docs/ERD.md`; `PRAGMA foreign_keys=ON` está activo en cada conexión.
- `uv run jupyter lab --ip=127.0.0.1 --port=8888` sirve solo en loopback con token o contraseña; el cuaderno `notebooks/dashboard.ipynb` registra una operación de prueba, la lee y muestra su asiento de `audit_log` sin imprimir secretos.
- `uv run lint-imports` pasa con los contratos de capas configurados.
- Los importes se almacenan como `Decimal`; ningún campo monetario usa `float`.

**Tests**

- Unitarios de dominio: validación de `Decimal`, fechas y códigos de error (`pytest`, sin dobles).
- Unitarios de aplicación con *fakes* en memoria: `registrar_operacion` y `obtener_operaciones`, incluidos `VALIDATION` y `CONFLICT` por duplicado.
- Integración de infraestructura contra SQLite efímero: migración `upgrade head`, FKs, constraints únicas, idempotencia y traducción de errores a códigos del catálogo.
- Contrato de presentación: `widgets.py` valida forma y llama solo a la fachada de aplicación.
- Arquitectura: `uv run lint-imports`.
- Punta a punta: `tests/e2e/test_fundacion_notebook.py` ejecuta el flujo del cuaderno sobre una base temporal.

## Fase 2 — Importación bancaria, efectivo y documentos

**Objetivo.** Incorporar los datos reales del titular con trazabilidad, sin credenciales bancarias y sin borrar originales.

**Entregables**

- Adaptadores `src/crypto_manager/banking/revolut_statements.py` con detección de cabeceras CSV/XLSX, normalización de fechas e importes y cálculo de `hash_fila`.
- `registrar_importacion` en aplicación: valida el lote, aplica idempotencia por `(fuente, sha256)` y por `hash_fila`, y escribe `import_batches`, `bank_transactions` y `audit_log` en una transacción.
- Registro de `cash_movements` y `counterparties` desde el cuaderno `02_efectivo.ipynb`.
- `archivar_documento` en `src/crypto_manager/documents/service.py`: almacenamiento en `private_documents/<uuid>.<ext>`, validación por cabecera de bytes, tamaño máximo 10 MB, comprobación de path traversal y metadatos en `documents`.
- `notebooks/03_documentos.ipynb`.

**Criterios de aceptación**

- Un CSV/XLSX exportado de Revolut se importa y sus filas se ven en `bank_transactions`; reimportar el mismo fichero no duplica filas y devuelve el lote existente.
- Una fila mal formada rechaza el lote o la fila según la política declarada, deja constancia en `import_batches.detalle_errores` y no escribe datos parciales.
- Los ficheros con extensión engañosa (por ejemplo PDF renombrado a `.png`) o superiores al límite se rechazan; una ruta con `../` nunca escapa de `private_documents/`.
- Ningún IBAN completo, contraseña ni token bancario aparece en base de datos, logs o cuadernos.

**Tests**

- Unitarios: normalización de importes y fechas, detección de MIME por cabecera, comprobación de rutas.
- Aplicación con *fakes*: idempotencia de lote y de fila, errores `VALIDATION` y `CONFLICT`.
- Integración: importación de un CSV/XLSX de muestra sobre SQLite y verificación de `import_batches`, `bank_transactions` y `audit_log`.
- Presentación: validación de tamaño y tipo antes de invocar el caso de uso.

## Fase 3 — Sincronización on-chain de solo lectura

**Objetivo.** Registrar transferencias USDC nativas de Base y Polygon PoS sin claves privadas ni envío de transacciones.

**Entregables**

- `src/crypto_manager/blockchain/rpc.py` y `networks.py` con Web3.py sobre HTTP, timeout, reintentos acotados y lista configurable de RPC por `chain_id` (Base `8453`: `https://mainnet.base.org`; Polygon `137`: `https://polygon.drpc.org`), más alternativa de nodo local.
- `src/crypto_manager/blockchain/`: consulta `eth_getLogs` del evento `Transfer` para el contrato USDC de cada red, desde el bloque configurado en `sync_history` hasta `latest` por lotes acotados.
- `sincronizar_cadena` en aplicación y `notebooks/04_blockchain.ipynb`.

**Criterios de aceptación**

- La sincronización inserta eventos en `blockchain_transactions` y una fila en `sync_history` con bloques leídos y estado.
- Repetir la sincronización del mismo rango no duplica eventos gracias a `(chain_id, tx_hash, log_index)`.
- Si el RPC público falla o limita peticiones, el caso de uso devuelve error `EXTERNO` con el estado `PARCIAL` o `ERROR` y permite reanudar desde el último bloque completado.
- No existe en el repositorio ninguna llamada a `eth_sendRawTransaction`, firma ni lectura de clave privada.

**Tests**

- Unitarios: decodificación de `Transfer`, conversión de `uint256` con 6 decimales a `Decimal`, selección de cartera propia.
- Aplicación con *fake* de cliente RPC: reanudación por bloques, idempotencia y error `EXTERNO`.
- Integración: cliente Web3.py contra un RPC simulado local con respuestas JSON-RPC fijas, sin red pública en CI.
- Arquitectura: `uv run lint-imports`.

## Fase 4 — Tipos de cambio, operaciones y conciliación

**Objetivo.** Valorar en euros y vincular cada operación con sus liquidaciones reales.

**Entregables**

- Cliente FX configurable (`fx_rate_source`, `fx_rate_provider`): consulta `https://api.frankfurter.dev/v2/rate/usd/eur?providers=ecb` con fecha opcional, caché en `exchange_rates` y sin clave.
- `obtener_tipo_cambio` y `valorar_en_euros`: si no hay tipo para la fecha, exigen introducción manual (`fuente = MANUAL`); nunca inventan un valor.
- `conciliar_operacion`: vincula `operations` con `payments` y los movimientos de `bank_transactions`, `cash_movements` o `blockchain_transactions`; detecta duplicados y descuadres.
- `notebooks/05_operaciones.ipynb`.

**Criterios de aceptación**

- Toda operación tiene `valor_eur` y `gasto_eur` en `Decimal`, con la fuente del tipo de cambio registrada en `exchange_rates`.
- La aplicación funciona sin red si los tipos se introducen manualmente o ya están cacheados.
- Un movimiento ya vinculado a una operación no puede vincularse a otra; un descuadre produce `CONFLICT` o `INTEGRIDAD` y no escribe.
- La conciliación queda registrada en `audit_log`.

**Tests**

- Unitarios: conversión y redondeo con `Decimal`, validación de moneda y fecha.
- Aplicación con *fakes*: tipo ausente, tipo manual, doble vinculación y descuadre.
- Integración: caché de `exchange_rates` y consulta simulada al cliente HTTP sin red pública.

## Fase 5 — Lotes fiscales e informe para revisión profesional

**Objetivo.** Calcular ganancias y pérdidas patrimoniales del IRPF para que un profesional cualificado revise la información.

**Entregables**

- `calcular_lotes_fiscales`: construye `tax_lots` por adquisición y consume por FIFO en cada transmisión de activos homogéneos (Manual Práctico IRPF 2025; DGT V1149-18 y V1604-18).
- `informar_ganancias`: genera `tax_events` por operación con ejercicio de `fecha_entrega`, gastos de adquisición y transmisión, y desglose de lotes en `detalle_lotes`.
- Aviso informativo sobre la regla de recompra del art. 33.5.e LIRPF, sin aplicarla automáticamente hasta resolver la consulta legal recogida en `docs/ASSUMPTIONS.md`.
- Exportación a XLSX (`openpyxl`) y CSV en local para revisión, sin presentación de declaraciones ni generación de modelos 172/173/721.
- `notebooks/06_fiscalidad.ipynb`.

**Criterios de aceptación**

- Ventas parciales de USDC adquiridas en fechas y precios distintos consumen primero los lotes más antiguos (FIFO) y dejan `cantidad_disponible` coherente.
- El ejercicio asignado a cada evento es el de `fecha_entrega`, con independencia de `fecha_liquidacion`.
- Los gastos directamente relacionados se descuentan del resultado; la suma de lotes consumidos coincide con la cantidad transmitida.
- El informe muestra aviso de revisión profesional y no contiene campos de presentación telemática.

**Tests**

- Unitarios de dominio, sin dobles: FIFO con tres adquisiciones y dos ventas parciales, permuta, imputación temporal, gastos y redondeo `Decimal`.
- Aplicación con *fakes*: regeneración de lotes, idempotencia y error `INTEGRIDAD` si falta el tipo de cambio.
- Integración: persistencia de `tax_lots` y `tax_events` en SQLite y exportación XLSX/CSV con tipos y columnas esperadas.

## Fase 6 — Seguridad, respaldo y cierre

**Objetivo.** Verificar las medidas de `docs/SECURITY.md` y cerrar la auditoría de coste €0.

**Entregables**

- Filtro de logging (`RedactingFilter`) que excluye secretos e importes de operaciones; comprobación de que `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/` están en `.gitignore`.
- Confirmación explícita antes de cualquier borrado de ficheros o bloqueo de datos personales, con asiento en `audit_log`.
- Procedimiento local de copia de seguridad y restauración de `data/app.db` y `private_documents/`, sin destino cloud.
- `docs/ZERO-COST-AUDIT.md` revisado frente a las dependencias y RPC realmente instalados y configurados.
- `notebooks/07_respaldo_y_auditoria.ipynb` y pruebas extremo a extremo del flujo completo con datos de muestra.

**Criterios de aceptación**

- `uv run pytest` pasa íntegro, incluidos `uv run lint-imports` y los tests de seguridad (path traversal, tamaño, MIME, ausencia de secretos en logs).
- El arranque de JupyterLab falla o exige token si se intenta sin autenticación; no hay opción `--no-token` ni `--ip=0.0.0.0` en los comandos documentados.
- La copia y restauración local recuperan el esquema, las filas y los hashes de `documents` y `audit_log`.
- La auditoría de coste registra €0/mes para cada dependencia e integración usada y documenta los límites de los RPC públicos.

**Tests**

- Seguridad: path traversal, MIME falso, tamaño excedido, filtro de logs, confirmación de borrado.
- Punta a punta: importación CSV → conciliación → valoración → lotes → informe → respaldo y restauración sobre datos de muestra.
