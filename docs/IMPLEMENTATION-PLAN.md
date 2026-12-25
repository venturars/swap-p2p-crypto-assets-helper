# Plan de implementación

La implementación consta de seis fases. La Fase 1 está implementada y verificada sobre `staging`; las fases 2 a 6 son trabajo pendiente y sus entregables se describen en futuro. El orden responde a una regla: primero el almacén y la interfaz mínima, después las entradas de datos, luego la conciliación y por último el cálculo fiscal.

## Fase 1 — Fundación y notebook funcional (implementada y verificada)

**Entregables reales**

- `pyproject.toml` con Python `>=3.12`, dependencias y extra `dev` (`pytest`, `import-linter`), 2 contratos de `import-linter` y configuración de `pytest`; `requirements.txt` y `.env.example`.
- `alembic.ini` en la raíz, `src/crypto_manager/migrations/env.py` y las migraciones `238fe829d9b3_initial_schema.py`, `b7c4e91a2d05_generic_asset_amounts.py` y `c2f8a10b4e71_rename_native_issuance.py` y `d4e7b91c3a20_operation_commission_pct.py` con las 17 tablas de `docs/ERD.md`, `UTCDateTime` (`String(40)` ISO-8601 UTC `Z`), `ExactDecimal(64)` para cantidades de activo sin float en SQLite, `created_at` en todas las tablas, `Numeric(20,2)` EUR y `Numeric(20,10)` tipos.
- `src/crypto_manager/config/settings.py`, `constants.py` y `logging.py`: ajustes desde `.env`, direcciones de contratos verificados y `RedactingFilter`/`redact_text` para credenciales.
- `src/crypto_manager/models/base.py`, `types.py` y `entities.py`; `database/session.py` con `PRAGMA foreign_keys=ON`, `journal_mode=WAL` y `session_scope`; `repositories/audit.py` con `record_audit`.
- `src/crypto_manager/operations/errors.py` (`DomainError`, `NotFoundError` y las clases previstas para fases futuras), `schemas.py` (Pydantic v2 con rechazo de `float`) y `service.py` (`create_operation`, `update_operation`, `link_bank_transaction`, `link_blockchain_transaction`, `get_operation`, `list_operations`, `add_movement`, `update_movement`, `cash_balance`, `list_movements`, `dashboard_summary`).
- `src/crypto_manager/documents/service.py` (carga, validación, vista previa, asociación, baja confirmada, inventario), `backup/service.py` (ZIP con manifiesto y hashes), `reports/exporter.py` (CSV/XLSX con `Decimal` como texto).
- `src/crypto_manager/ui/dashboard.py` con `build_dashboard`: 8 pestañas (4 operativas y 4 informativas de fases pendientes, sin datos simulados) y `src/crypto_manager/ui/dashboard.ipynb` como raíz de composición.
- `tests/conftest.py` y `tests/test_*.py` planos: **98 tests** recogidos.

**Verificación realizada**

- `uv run alembic upgrade head` crea el esquema sobre una base limpia sin `-c`.
- `uv run pytest`: 98 tests en verde (configuración, 17 tablas y constraints, `UTCDateTime`, exactitud `Decimal`, operaciones y efectivo con auditoría `before`/`after`, documentos, exportación, respaldo/restauración y callbacks de UI).
- `uv run lint-imports`: 2 contratos kept, 0 broken.
- `src/crypto_manager/ui/dashboard.ipynb` ejecutable en `127.0.0.1` con token.

**Pendiente de fases posteriores:** importación bancaria y escrituras en `import_batches`/`bank_transactions`/`sync_history` (Fase 3), sincronización on-chain y `wallets`/`blockchain_transactions` (Fase 2), motor de conciliación (Fase 4), cálculo de `tax_lots`/`tax_events` y tipos de cambio (Fase 5), y bloqueo RGPD, cifrado de copias, `PRAGMA integrity_check` y mapeo de `code` en la UI (Fase 6).

## Fase 2 — Blockchain (pendiente)

**Objetivo.** Registrar carteras propias y eventos `Transfer` de contratos ERC-20 configurados mediante RPC público de solo lectura.

**Entregables previstos**

- Registro y validación de `wallets` y `tokens` a partir de `config/constants.py` (Base 8453, `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913`; Polygon 137, `0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359`), rechazando USDbC y contratos no nativos.
- Cliente `blockchain/rpc.py` con Web3.py sobre HTTP, timeout, reintentos acotados, `eth_getLogs` del evento `Transfer` y lotes de bloques.
- Escritura de `blockchain_transactions` (con `raw_payload`, `confirmation_status`, `reorged_at`) y `sync_history` (con `checkpoint`, `start_block`, `end_block`); uso futuro de `SYNC_ON_STARTUP`.
- Pestaña Wallets del tablero con datos reales.

**Criterios de aceptación**

- La sincronización respeta la unicidad `(chain_id, tx_hash, log_index)`, convierte `uint256` de 6 decimales a `Decimal` y reanuda desde el último bloque completado.
- Sin firma, sin `eth_sendRawTransaction` y sin claves privadas; ante fallo del RPC se registra `error_summary` saneado y se permite configurar otro endpoint público o un nodo local.

**Tests previstos:** decodificación de `Transfer`, reanudación y errores con dobles del cliente RPC, e integración sobre JSON-RPC simulado sin red pública.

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

- Bloqueo de datos personales y asientos de bloqueo/exportación, ligados a la política de conservación.
- Redacción de importes y rutas absolutas en logs y mapeo de `DomainError.code` a mensajes en la UI.
- `PRAGMA integrity_check` y comprobación de `audit_log` en la restauración; cifrado del ZIP de respaldo.
- Revisión final de la auditoría €0/mes con todas las integraciones activas.
