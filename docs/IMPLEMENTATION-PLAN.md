# Plan de implementación

La implementación consta de seis fases. Las fases 1 y 2 están implementadas y verificadas sobre `staging`; las fases 3 a 6 son trabajo pendiente y sus entregables se describen en futuro. El orden responde a una regla: primero el almacén y la interfaz mínima, después las entradas de datos, luego la conciliación y por último el cálculo fiscal.

## Fase 1 — Fundación y notebook funcional (implementada y verificada)

**Entregables reales**

- `pyproject.toml` con Python `>=3.12`, dependencias y extra `dev` (`pytest`, `import-linter`), 2 contratos de `import-linter` y configuración de `pytest`; `requirements.txt` y `.env.example`.
- `alembic.ini` en la raíz, `src/crypto_manager/migrations/env.py` y las migraciones `238fe829d9b3_initial_schema.py`, `b7c4e91a2d05_generic_asset_amounts.py` y `c2f8a10b4e71_rename_native_issuance.py` y `d4e7b91c3a20_operation_commission_pct.py` con las 17 tablas de `docs/ERD.md`, `UTCDateTime` (`String(40)` ISO-8601 UTC `Z`), `ExactDecimal(64)` para cantidades de activo sin float en SQLite, `created_at` en todas las tablas, `Numeric(20,2)` EUR y `Numeric(20,10)` tipos.
- `src/crypto_manager/config/settings.py`, `constants.py` y `logging.py`: ajustes desde `.env`, constantes de activos y `RedactingFilter`/`redact_text` para credenciales. Las direcciones de contratos pasaron a la base en la Fase 2, en el catálogo creado por la migración `a9d3e6f1c825_network_token_catalog.py`.
- `src/crypto_manager/models/base.py`, `types.py` y `entities.py`; `database/session.py` con `PRAGMA foreign_keys=ON`, `journal_mode=WAL` y `session_scope`; `repositories/audit.py` con `record_audit`.
- `src/crypto_manager/operations/errors.py` (`DomainError`, `NotFoundError` y las clases previstas para fases futuras), `schemas.py` (Pydantic v2 con rechazo de `float`) y `service.py` (`create_operation`, `update_operation`, `link_bank_transaction`, `link_blockchain_transaction`, `get_operation`, `list_operations`, `add_movement`, `update_movement`, `cash_balance`, `list_movements`, `dashboard_summary`).
- `src/crypto_manager/documents/service.py` (carga, validación, vista previa, asociación, baja confirmada, inventario), `backup/service.py` (ZIP con manifiesto y hashes), `reports/exporter.py` (CSV/XLSX con `Decimal` como texto).
- `src/crypto_manager/ui/dashboard.py` con `build_dashboard`: 8 pestañas (4 operativas y 4 informativas de fases pendientes, sin datos simulados) y `src/crypto_manager/ui/dashboard.ipynb` como raíz de composición.
- `tests/conftest.py` y `tests/test_*.py` planos: **99 tests** recogidos.

**Verificación realizada**

- `uv run alembic upgrade head` crea el esquema sobre una base limpia sin `-c`.
- `uv run pytest`: 99 tests en verde al cerrar la fase; la suite actual tiene 228 tests (configuración, 17 tablas y constraints, `UTCDateTime`, exactitud `Decimal`, operaciones y efectivo con auditoría `before`/`after`, documentos, exportación, respaldo/restauración y callbacks de UI).
- `uv run lint-imports`: 2 contratos kept, 0 broken.
- `src/crypto_manager/ui/dashboard.ipynb` ejecutable en `127.0.0.1` con token.

**Pendiente de fases posteriores:** importación bancaria y escrituras en `import_batches`/`bank_transactions` y en la parte bancaria de `sync_history` (Fase 3), motor de conciliación (Fase 4), cálculo de `tax_lots`/`tax_events` y tipos de cambio (Fase 5), y bloqueo RGPD, cifrado de copias, `PRAGMA integrity_check` y mapeo de `code` en la UI (Fase 6).

## Fase 2 — Blockchain (implementada y verificada)

**Objetivo.** Registrar carteras propias y leer eventos `Transfer` de contratos ERC-20 configurados mediante RPC de solo lectura.

**Entregables reales**

- Registro de `wallets` y `tokens` a partir del catálogo de la base (Base 8453 y Polygon 137), con `validate_contract` en `blockchain/networks.py`, que rechaza los contratos que no están en el registro. El catálogo vive en `catalog_networks` y `catalog_tokens` desde la migración `a9d3e6f1c825`; lo administra el cuaderno `catalog` con alta, edición y baja lógica, y la prueba de RPC es de solo lectura. Las carteras usan el modelo unificado (`wallets`, `wallet_networks`, `wallet_tokens`; migración `f3a8c1d5e902`) y se gestionan en el cuaderno `wallet_registry`, sin siembra desde la configuración.
- `blockchain/rpc.py` (`RpcClient`): Web3.py sobre HTTP, timeout, reintentos acotados (`RetryPolicy`), límite de llamadas (`RateLimiter`), `chain_id`, `block_number`, `block_timestamp` y `get_logs` del evento `Transfer`, sin métodos de escritura.
- `blockchain/transfers.py`: decodificación de `Transfer` y conversión de `uint256` a `Decimal` con los decimales del token.
- `blockchain/sync.py`: resolución del bloque de inicio a partir de `CHAIN_SYNC_START_DATE` (primer bloque igual o posterior a la fecha), lotes de bloques, escritura de `blockchain_transactions` y `sync_history` (`checkpoint` con `start_date` y `last_completed_block`, `start_block`, `end_block`), y reanudación desde el último bloque completado.
- `CHAIN_SYNC_START_DATE` sin valor por defecto: `Settings` acepta el texto y `sync_start_date` valida el formato al sincronizar, no al cargar la configuración. `checkpoint.start_date` conserva la fecha de la primera resolución.
- `WalletService.sync_chain`, `sync_all`, `overview`, `sync_wallet` (delega en `sync_chain` por cada red de la cartera) y `reset_chain_sync` (rebobinado explícito del punto de control de una red), y pestaña Wallets del tablero con datos reales y botón de sincronización. La sincronización recorre los tokens que las carteras activas siguen en cada red, con un único checkpoint por red y diagnóstico saneado del error del RPC.
- Un evento entre carteras propias se guarda como una sola fila `outgoing` y queda fuera de los saldos.

**Criterios de aceptación**

- La sincronización respeta la unicidad `(chain_id, tx_hash, log_index)`, convierte `uint256` de 6 decimales a `Decimal` y reanuda desde el último bloque completado.
- Sin firma, sin `eth_sendRawTransaction` y sin claves privadas. Ante un fallo del RPC se registra `error_summary` saneado y la ejecución queda como fallida; el endpoint es configurable (`BASE_RPC_URL`, `POLYGON_RPC_URL` o la variable que indica la entrada de cada red en el catálogo).

**Límites declarados**

- Confirmación por lote: cada lote completado queda confirmado y visible desde otro proceso en `sync_history`. Un fallo o un corte solo pierde el lote en curso, y la reanudación parte de `last_completed_block + 1` sin duplicar filas. `sync_chain` confirma mediante un callback inyectado por `WalletService`.
- Sin detección de reorganizaciones: los eventos se guardan con `confirmation_status` `confirmed` y `reorged_at` vacío.
- `SYNC_ON_STARTUP` sigue reservada y no activa ninguna tarea.

**Verificación realizada**

- Registro histórico del cierre de la Fase 2. El recuento actual de tests figura en `README.md` (352 tras la unificación de carteras).
- `uv run pytest`: 228 tests en verde, con los de decodificación de `Transfer`, reanudación, errores del RPC y saldos internos con dobles del cliente RPC, sin red pública.
- `uv run lint-imports`, `uv run ruff check .`, `uv run ruff format --check .` y `uv run alembic check` en verde.

## Fase 3 — Banca (pendiente)

**Objetivo.** Importar extractos CSV/XLSX de Revolut España sin credenciales bancarias, conservando los originales.

**Entregables previstos**

- Implementación de `banking/revolut_statements.py` sobre la interfaz `BankProvider` de `banking/base.py`, solo como respaldo para historial antiguo y manejo de `import_batches`, `bank_accounts`, `counterparties` y `bank_transactions`.
- Detección de duplicados por `fingerprint` y `(account_id, provider_tx_id)`, conservación de `raw_payload` y del fichero original.
- Pestaña Banca del tablero con saldos reales en `AccountingService.dashboard_summary` (hoy `eur_revolut_balance` es `Decimal("0.00")`).

**Criterios de aceptación**

- Un extracto de muestra se importa sin duplicados al repetirlo; las filas rechazadas no dejan escrituras parciales y `summary_json` documenta el resultado.
- Sin IBAN completo, sin contraseñas bancarias y sin acceso a Open Banking (requiere TPP eIDAS/OBIE).

**Tests previstos:** normalización de importes/fechas, idempotencia de lote y fila, constraints únicas y traza en `audit_log`.

## Fase 4 — Conciliación (pendiente)

**Objetivo.** Vincular operaciones con movimientos bancarios, de efectivo y on-chain mediante `payments` y los campos `operation_id`.

**Entregables previstos**

- `reconciliation/engine.py`: sugerencias por importe `Decimal`, fecha y contraparte, confirmación manual y reglas de unicidad.
- Vinculaciones auditadas sin destruir `raw_payload` ni los originales importados.
- Pestaña Conciliación del tablero.

**Criterios de aceptación**

- Un movimiento ya vinculado no se asigna a otra operación; los descuadres se muestran sin sugerencias inventadas.

**Tests previstos:** sugerencias, rechazo de doble vinculación y auditoría `before`/`after`.

## Fase 5 — Fiscalidad e informes (pendiente)

**Objetivo.** Calcular lotes y eventos orientativos del IRPF español para revisión de un profesional cualificado.

**Entregables previstos**

- `taxation/engine.py`: lotes FIFO sobre `tax_lots` y eventos en `tax_events`, con `methodology`, `explanation` JSON y `review_status`; imputación al ejercicio de `occurred_at`, gastos y conversión EUR con `exchange_rates` (Frankfurter/BCE o tipo manual).
- Pestaña Fiscalidad del tablero y exportación para revisión; sin presentación de declaraciones ni modelos 172/173/721.

**Criterios de aceptación**

- Ventas parciales consumen primero los lotes más antiguos, `remaining_quantity` no es negativo y `gain_loss_eur` usa `Decimal`.
- Sin tipo de cambio para la fecha se exige valor manual y se guarda la fuente; no se inventa ningún valor.

**Tests previstos:** FIFO con varias adquisiciones, permutas, gastos, imputación temporal y error por tipo ausente.

## Fase 6 — Hardening (parcial; cierre pendiente)

**Base ya implementada en Fase 1:** `RedactingFilter` para credenciales, `.gitignore`, permisos `0700`/`0600`, confirmación explícita de borrado de documentos y restauración, y respaldo verificado por manifiesto y hashes.

**Pendiente**

- Bloqueo de datos personales de las tablas distintas de carteras y asientos de bloqueo/exportación, ligados a la política de conservación. El bloqueo y la purga de carteras ya están implementados.
- Redacción de importes y rutas absolutas en logs y mapeo de `DomainError.code` a mensajes en la UI.
- `PRAGMA integrity_check` y comprobación de `audit_log` en la restauración; cifrado del ZIP de respaldo.
- Revisión final de la auditoría €0/mes con todas las integraciones activas.
