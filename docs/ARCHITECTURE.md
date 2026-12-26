# Mapa de capas

Este fichero describe la arquitectura implementada y las decisiones estables del proyecto. La aplicación es local-first y se ejecuta en el equipo del titular con

## Mapa de capas

El contrato `layers` de `import-linter` en `pyproject.toml` define cuatro niveles de dependencia:

| Rol                           | Ruta o glob                                                                                           | Notas                                                                                                                                                                                                                                                                                           |
| ----------------------------- | ----------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Presentación (UI)             | `src/crypto_manager/ui/` (incluye `dashboard.ipynb`)                                                 | `build_dashboard` construye 8 pestañas ipywidgets, valida la forma y muestra resultados. No importa `models`, `banking`, `blockchain` ni `web3` (contrato `forbidden`).                                                                                                                         |
| Servicios y reglas de negocio | `src/crypto_manager/operations/`, `accounting/`, `reconciliation/`, `taxation/`, `documents/`, `backup/`, `reports/` | Reciben una `Session` de SQLAlchemy inyectada. Hoy están implementados `operations`, `accounting`, `documents`, `backup` y `reports`; `reconciliation` y `taxation` son módulos de fases pendientes.                                                                                                          |
| Integraciones aisladas        | `src/crypto_manager/banking/`, `blockchain/`                                                          | Contratos y clientes aislados del resto de la aplicación. `banking/base.py` define `BankProvider` (7 métodos abstractos); `enable_banking.py` implementa lectura AIS de solo lectura vía Enable Banking (AISP registrado, modalidad gratuita de cuentas vinculadas propias, JWT RS256) y `revolut_statements.py` no usa credenciales ni scraping. `blockchain/` implementa la lectura on-chain de solo lectura de Fase 2: `networks.py` (redes y contratos verificados), `rpc.py` (cliente RPC), `transfers.py` (decodificación de `Transfer`), `sync.py` (resolución de la fecha de inicio, lotes y puntos de control) y `wallets.py` (registro de carteras propias). |
| Repositorios y base de datos  | `src/crypto_manager/repositories/`, `database/`, `models/`, `migrations/`                             | `record_audit`, utilidades de repositorio, `session_scope`, 17 entidades ORM multi-activo, `UTCDateTime`, `ExactDecimal` y migraciones `238fe829d9b3_initial_schema.py` y `b7c4e91a2d05_generic_asset_amounts.py`, `c2f8a10b4e71_rename_native_issuance.py` y `d4e7b91c3a20_operation_commission_pct.py`.                                    |
| Configuración y platform      | `src/crypto_manager/config/`                                                                          | `Settings` (pydantic-settings sobre `.env`), constantes de red y contratos de activos y `RedactingFilter` para logging. No contiene arranque de JupyterLab: el arranque está documentado en `README.md` y en el cuaderno de `src/crypto_manager/ui/`.                                                                         |
| Raíz de composición           | `src/crypto_manager/ui/dashboard.py`, `src/crypto_manager/ui/dashboard.ipynb`, `src/crypto_manager/ui/wallet_explorer.py`, `src/crypto_manager/ui/wallet_explorer.ipynb`, `src/crypto_manager/ui/wallet_registry.py`, `src/crypto_manager/ui/wallet_registry.ipynb` | `build_dashboard` y las callbacks abren `session_scope()`, instancian `OperationService`, `CashService`, `AccountingService` y `DocumentService`, y cierran la transacción. El cuaderno llama a `get_settings()`, `ensure_directories()`, `init_db()` y `build_dashboard(settings)`. El explorador de carteras (segunda raíz de composición) abre una `Session` por selección y llama a `WalletService`; la carga solo lee la base local. Su cuaderno solo llama a `show_wallet_explorer()`, y el botón «Sincronizar cartera» es su única llamada al RPC, a través de `WalletService.sync_wallet`. El registro de carteras (`wallet_registry`, tercera raíz) abre una `Session` por acción, llama a `WalletRegistryService` y no importa `models`, `blockchain` ni `web3`; no consulta la red. |
| Pruebas                       | `tests/*.py` (planos)                                                                                 | 360 tests sobre configuración, modelos, operaciones, documentos, exportación/respaldo, UI, decodificación de `Transfer`, sincronización on-chain por red y por cartera, registro de carteras, migración de carteras y blindaje de `ensure_schema` (`test_schema_guard.py`).                                                                                                                                                                                                      |

**Invariantes de frontera**

1. La dependencia apunta siempre hacia dentro, según el contrato `layers` de `import-linter`: `ui` → servicios → `banking`/`blockchain` → `repositories`/`database`/`models`/`config`. No hay ciclos.
2. El contrato `forbidden` impide que `ui` importe `crypto_manager.models`, `crypto_manager.blockchain`, `crypto_manager.banking` o `web3`, (imports directos; se permiten importaciones transitivas a través de los servicios).
3. Los servicios reciben `Session` por inyección y traducen los fallos de negocio a `DomainError`; la UI no contiene cálculo fiscal ni acceso directo a los modelos.
4. Los importes y cantidades viajan como `Decimal`; los esquemas Pydantic rechazan `float` y los exportadores rechazan cualquier `float` antes de escribir CSV/XLSX.
5. Las integraciones externas son de solo lectura: no hay credenciales bancarias, claves privadas ni envío de transacciones on-chain.

## Framework

| Ruta impuesta                               | Rol                                    | Restricción                                                                                                                                                                               |
| ------------------------------------------- | -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `src/crypto_manager/ui/` | Presentación: JupyterLab e ipywidgets como punto de entrada interactivo | Arranque en `127.0.0.1` con token; sin credenciales ni secretos en celdas. |
| `src/crypto_manager/models/`, `src/crypto_manager/migrations/` | SQLAlchemy 2.x y Alembic               | `alembic.ini` en la raíz; `uv run alembic upgrade head` sin `-c`. `PRAGMA foreign_keys=ON` y `journal_mode=WAL` en cada conexión SQLite.                                                  |

JupyterLab, SQLAlchemy, Pydantic y Web3.py se tratan como capas exteriores: el núcleo de reglas no depende de la UI ni del protocolo.

## Intensidad y organización

- Linter y formateador: `ruff==0.15.7` (MIT, sin cuenta ni clave), configurado en `pyproject.toml` con `select = ["E4", "E7", "E9", "F", "I", "UP", "B"]`, línea 100 y exclusión de migraciones autogeneradas y cuadernos; comandos `uv run ruff check .` y `uv run ruff format --check .`.
- Intensidad: completa. Hay reglas de negocio verificables: validación `Decimal` y signos, saldos con `Decimal`, contraintes únicas, auditoría `before`/`after`, confirmación de borrado y verificación de integridad de respaldos.
- Organización: un único paquete `src/crypto_manager` dividido por subdominios, con dependencia siempre hacia `repositories`/`database`/`models`/`config` y sin ciclos.
- Nombres de archivo: `snake_case`; un servicio o familia de entidades por fichero.
- Estilo de los casos de uso: servicios con métodos explícitos sobre `Session` inyectada, esquemas Pydantic para entrada y resultados en `Decimal` o listas de entidades mapeadas en UI.

## Vocabulario de operaciones

**Implementado** (nombres reales en el código):

- `OperationService.create_operation`, `update_operation`, `link_bank_transaction`, `link_blockchain_transaction`, `get_operation`, `list_operations`.
- `CashService.add_movement`, `update_movement`, `cash_balance`, `list_movements`.
- `AccountingService.dashboard_summary`.
- `WalletService.sync_chain`, `sync_all`, `overview`.
- `DocumentService.upload`, `resolve_path`, `read_preview`, `read_bytes`, `get_document`, `associate`, `unassociate`, `update_description`, `delete_document`, `list_documents`, `inventory_rows`.
- `BackupService.create_backup`, `restore_backup`.
- `export_operations`, `export_cash_movements`, `export_documents_inventory`, `export_rows`.
- `record_audit`, `build_dashboard`, `session_scope`, `init_db`, `get_settings`, `redact_text`.

**Lenguaje de diseño previsto para fases posteriores** (no existe todavía en el código): `registrar_importacion` y `clasificar_transaccion` (Fase 3), `conciliar_operacion` (Fase 4), `calcular_lotes_fiscales`, `informar_ganancias` y `valorar_en_euros` (Fase 5), y el verbo de lectura `obtener` para consultas futuras.

## Errores de dominio

- Catálogo en `src/crypto_manager/operations/errors.py`: `ErrorKind` (`VALIDATION`, `NOT_FOUND`, `CONFLICT`, `INTEGRIDAD`, `EXTERNO`) y `DomainError(ValueError)` con `code`, `kind` y `message`.
- `NotFoundError` hereda de `DomainError` y `LookupError`; `ConflictError`, `IntegrityError` y `ExternalError` están definidos para fases posteriores y hoy no se lanzan desde los servicios.
- La UI captura excepciones en `_run` y muestra `redact_text(str(exc))`; todavía no mapea `code` a mensajes específicos (mejora prevista para Fase 6).
- `redact_text` y `RedactingFilter` (`src/crypto_manager/config/logging.py`) ocultan tokens, contraseñas, claves, `Bearer`, claves `0x` de 64 hex y patrones `sk-`/`ghp_`/JWT. No redactan importes ni rutas absolutas (mejora prevista).

## Verificación de fronteras

- Herramienta: `import-linter`, en dependencias de desarrollo de `pyproject.toml`, sin cuenta ni pago.
- Contratos: 2 en `pyproject.toml` — `Capas de la aplicación local` (`layers`) y `UI sin acceso directo a modelos ni Web3` (`forbidden`).
- Comando: `uv run lint-imports`
- Resultado verificado: **2 kept, 0 broken**.

## Flujos de datos implementados

1. **Operaciones.** El formulario de la pestaña Operaciones construye `OperationCreate` con `Decimal` y fecha UTC; `build_dashboard` abre `session_scope()` y llama a `OperationService.create_operation`, que genera UUID, escribe `operations` y registra `audit_log` con `after_json`. `update_operation` aplica `UPDATE` con `updated_at` y deja `before_json`/`after_json`.
2. **Efectivo.** `CashService.add_movement` y `update_movement` validan esquemas Pydantic y auditan; `cash_balance` suma entradas menos salidas en `Decimal`.
3. **Resumen del tablero.** `AccountingService.dashboard_summary` devuelve saldos `Decimal` de efectivo y `crypto_balances` por código de activo y `chain_id`, además de los totales agregados por activo, contadores del mes en `Europe/Madrid`, movimientos sin vincular y último estado de `sync_history`; `eur_revolut_balance` es `Decimal("0.00")` hasta la Fase 3.
4. **Documentos.** `DocumentService.upload` valida extensión permitida, tamaño máximo y cabecera mágica de `.pdf/.jpg/.jpeg/.png`, escribe con `open("xb")` y `chmod(0o600)` bajo `private_documents/<uuid>.<ext>`, calcula SHA-256 y registra `audit_log`. `resolve_path` impide rutas absolutas y `..`. `delete_document` exige `confirm_delete=True`, registra `before_json` y elimina fichero y fila.
5. **Exportación.** `reports/exporter.py` escribe CSV (UTF-8 BOM) o XLSX con `Decimal` convertido a cadena y rechazo explícito de `float`.
6. **Respaldo y restauración.** `BackupService.create_backup` confirma la sesión, copia SQLite con `sqlite3.Connection.backup()`, empaqueta `app.db`, `private_documents/` y `manifest.json` con SHA-256 en un ZIP `0600`. `restore_backup` exige `confirm=True`, comprueba rutas seguras del ZIP, hashes del manifiesto y la cabecera `SQLite format 3\x00` antes de reemplazar ficheros.
7. **Sincronización on-chain.** La UI abre una sesión con `session_scope()` por red y `WalletService.sync_chain` recibe esa sesión; después consulta en solo lectura el RPC de la red y `blockchain/sync.py` lee `Transfer` ERC-20 de las carteras propias por lotes de bloques, escribe `blockchain_transactions` y `sync_history` con puntos de control. `sync_chain` confirma cada lote mediante un callback inyectado por `WalletService`, y también confirma un fallo, que queda como `failed` con `error_summary` saneado. La pestaña Wallets se refresca tras cada red. Un evento entre carteras propias se guarda como una sola fila `outgoing` y queda fuera de los saldos. `WalletService.sync_wallet` hace lo mismo para una pareja cartera y red, y devuelve una entrada por red: `blockchain/sync.py` `sync_wallet` reanuda desde su punto de control `wallet:<id>:<chain_id>` (bloque 0 la primera vez), sincroniza solo los tokens que esa cartera sigue en esa red, guarda solo los eventos de esa cartera y no cambia los puntos de control de la red. Sin tokens seguidos, registra `completed` sin llamar al RPC. La clasificación de transferencias entre propias usa solo las carteras activas; una cartera dada de baja deja de contar como propia. `dashboard_summary` ignora las filas con `target` `wallet:%` al calcular el último estado de sincronización.

**Flujos pendientes (no implementados hoy):** clasificación e importador CSV/XLSX de respaldo (Fase 3), motor de conciliación (Fase 4), cálculo de lotes FIFO, eventos IRPF y tipos de cambio (Fase 5), y bloqueo RGPD de las tablas distintas de carteras, mapeo de códigos de error y endurecimiento final (Fase 6). `SYNC_ON_STARTUP` en `.env.example` está reservado para esas futuras sincronizaciones y hoy no activa ninguna tarea.

## Decisiones y límites

| Decisión                           | Detalle                                                                                                                                                                                                                                                                                                                                                                                               | Límite                                                                                                                               |
| ---------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------ |
| Local-first y €0/mes               | Todo se ejecuta en el equipo del titular; SQLite y ficheros en local. Sin SaaS ni almacenamiento cloud.                                                                                                                                                                                                                                                                                               | Los RPC públicos no garantizan disponibilidad ni SLA en fases futuras; se permite otro RPC público o nodo local.                     |
| Revolut sin Open Banking           | La importación de extractos CSV/XLSX pertenece a Fase 3, sin credenciales bancarias.                                                                                                                                                                                                                                                                                                                  | El acceso Open Banking de Revolut exige TPP regulado con eIDAS/OBIE; no aplicable a uso personal sin licencia.                       |
| Precisión                          | `Decimal`, `Numeric(20,2)` EUR, `ExactDecimal(64)` sobre `String(64)` para cantidades cripto, `Numeric(20,10)` tipos; rechazo de `float` en esquemas y exports.                                                                                                                                                                                                                                       | `ExactDecimal` evita la pérdida de precisión de `Numeric` en SQLite a 18 decimales; ningún cálculo fiscal está implementado todavía. |
| Auditoría                          | Corrección mediante `UPDATE` con `updated_at` y `audit_log` `before_json`/`after_json`; conservación de `raw_payload` y ficheros originales.                                                                                                                                                                                                                                                          | Sin bloqueo RGPD ni exportación auditada todavía (previsto para Fase 6, ligado a la política de conservación).                                      |
| Esquema multi-activo y contratos verificados | `assets` y `tokens` separan el activo económico genérico de cada despliegue; `operations` y `blockchain_transactions` admiten activos adicionales sin migración; las carteras admiten redes y tokens seguidos adicionales mediante `wallet_networks` y `wallet_tokens`, también sin migración. El registro `VERIFIED_CONTRACTS` en `constants.py`, validado en `blockchain/networks.py`, define los contratos ERC-20 aceptados; hoy contiene dos direcciones verificadas en Base y Polygon PoS. | Cada despliegue en cadena se trata como activo fiscal distinto (H-04 cerrado).                                                             |
| Alcance fiscal                     | Las tablas `tax_lots` y `tax_events` existen en el esquema; la lógica llega en Fase 5.                                                                                                                                                                                                                                                                                                                | La aplicación no presenta declaraciones ni modelos 172/173/721.                                                                      |

## Excepciones y decisiones

| Fecha      | Regla    | Decisión                                                                                                     | Motivo                                                                                                        |
| ---------- | -------- | ------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------- |
| 2026-12-25 | R-INF-01 | Los servicios reciben `Session` inyectada y `ui/dashboard.py` usa `session_scope()` como raíz de composición | El tablero abre y cierra la transacción en cada callback; los servicios no crean motores ni sesiones propias. |
| 2026-12-25 | R-ERR-05 | `DomainError` con `code`, `kind` y `message`; UI muestra `redact_text(str(exc))`                             | La redacción de mensajes por `code` y la redacción de importes en logs quedan previstas para Fase 6.          |
