## Spec

> Estado: **Borrador** · Creada: 2026-12-25 · Aprobada: —

Este documento recoge la spec, el plan y las tasks de la primera tarea, siguiendo las plantillas de `issue-spec`. El alcance cubre la documentación técnica previa y la Fase 1 del plan (`docs/IMPLEMENTATION-PLAN.md`), implementada y verificada: fundación del proyecto, esquema SQLite versionado y tablero funcional en JupyterLab. Las fases 2 a 6 quedan descritas como trabajo pendiente.

### Metadata

- **Componente(s) Afectado(s):** `docs/`, `AGENTS.md`, `README.md`, `alembic.ini`, `migrations/`, `notebooks/`, `src/crypto_manager/{config,models,database,repositories,operations,documents,backup,reports,ui,banking,blockchain,reconciliation,taxation}`, `tests/`, `pyproject.toml`
- **Impacto:** Alto

### Requerimientos funcionales

- [ ] **RF-01:** Tener los documentos `docs/ARCHITECTURE.md`, `docs/ERD.md`, `docs/IMPLEMENTATION-PLAN.md`, `docs/DEPENDENCIES.md`, `docs/SECURITY.md`, `docs/ZERO-COST-AUDIT.md`, `docs/ASSUMPTIONS.md`, `docs/CONSTITUTION.md`, `AGENTS.md` y `README.md`, con contenido coincidente con el código de Fase 1 y los huecos recogidos en `docs/ASSUMPTIONS.md`.
- [ ] **RF-02:** Instalar el proyecto en local con Python 3.12+, `uv` o `pip`, y las dependencias de `pyproject.toml`, sin cuenta, API key ni pago.
- [ ] **RF-03:** Crear el esquema SQLite de las 17 tablas de `docs/ERD.md` con `uv run alembic upgrade head` (sin `-c`), incluidos FKs, índices y constraints únicas, `UTCDateTime` (`String(40)` ISO-8601 UTC `Z`), `created_at` en todas las tablas, `Numeric(20,2)` EUR, `Numeric(38,6)` USDC, `Numeric(20,10)` tipos y `PRAGMA foreign_keys=ON`.
- [ ] **RF-04:** Registrar, corregir y leer operaciones y movimientos de efectivo desde `notebooks/dashboard.ipynb` mediante `build_dashboard` (`src/crypto_manager/ui/dashboard.py`) y `session_scope`, con `Decimal`, y dejar `audit_log` con `before_json`/`after_json` en cada alta o corrección.
- [ ] **RF-05:** Verificar las fronteras de capas con `import-linter` mediante `uv run lint-imports` (2 contratos en `pyproject.toml`: capas y prohibición de imports de `models`/`banking`/`blockchain`/`web3` desde `ui`).
- [ ] **RF-06:** Mantener excluidos `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/` del control de versiones en `.gitignore`.
- [ ] **RF-07 (DP-01; RGPD 5):** Asignar una finalidad documentada a cada campo de datos personales, recoger solo los campos necesarios y fijar la política de conservación de `docs/ERD.md`; el plazo y el bloqueo quedan previstos para Fase 6.
- [ ] **RF-08 (DP-02; RGPD 6, RGPD 2.2.c):** Declarar en `docs/CONSTITUTION.md` la base jurídica del tratamiento local (consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal); los datos de contrapartes quedan sujetos a la consulta legal CL-01.
- [ ] **RF-09 (DP-09; RGPD 25):** Aplicar valores por defecto restrictivos: sin IBAN completo, sin NIF de contrapartes, directorios `0700`, fichero SQLite y documentos/respaldos `0600`, y sin telemetría.
- [ ] **RF-10 (DP-11; RGPD 32, LOPDGDD 5):** Redactar tokens, contraseñas y claves en logs y mensajes de UI mediante `redact_text`/`RedactingFilter`, y conservar copia local ZIP verificada por `manifest.json` y SHA-256. La redacción de importes y rutas absolutas queda prevista para Fase 6.
- [ ] **RF-11 (DP-12; RGPD 33, RGPD 34):** Registrar altas, correcciones, vinculaciones y bajas confirmadas en `audit_log` con `before_json`/`after_json`, sin secretos; los asientos de bloqueo y exportación quedan previstos para Fase 6.
- [ ] **RF-12 (DP-13; LOPDGDD 32, previsto para Fase 6):** Bloquear los datos personales antes de destruirlos al terminar el plazo fiscal, tras confirmación explícita. Hoy no existe mecanismo de bloqueo; solo baja confirmada de documentos.

### Requerimientos no funcionales (límites)

- [ ] **RNF-01:** Coste recurrente €0/mes; sin SaaS, sin base de datos hosted, sin almacenamiento cloud y sin envío de datos a IA externa (`docs/ZERO-COST-AUDIT.md`).
- [ ] **RNF-02:** JupyterLab solo en `127.0.0.1` con token o contraseña, según `README.md` y `notebooks/dashboard.ipynb`; sin `--no-token`, `--ip=0.0.0.0` ni `--allow-root`.
- [ ] **RNF-03:** Aritmética exacta con `Decimal`; los esquemas Pydantic y los exportadores rechazan `float` y no hay columnas `FLOAT`/`REAL`.
- [ ] **RNF-04:** Corrección auditada: `UPDATE` sobre la fila con `updated_at` y `audit_log` `before_json`/`after_json`; se conservan `raw_payload`, los ficheros originales importados y los justificantes cargados. El estado previo queda conservado en `audit_log` y en los payloads `raw_payload`.
- [ ] **RNF-05:** `ui` no importa `models`, `banking`, `blockchain` ni `web3`; los servicios reciben `Session` inyectada y las integraciones externas quedan aisladas y son de solo lectura.
- [ ] **RNF-06:** Sin credenciales bancarias, sin Open Banking, sin claves privadas ni envío de transacciones on-chain.
- [ ] **RNF-07:** La fiscalidad es información para revisión profesional; hoy no hay cálculo fiscal (Fase 5) ni presentación de declaraciones o modelos 172/173/721.

### Criterios de aceptación

- **Escenario 1: Documentación inicial completa**
  - **Dado que:** El proyecto dispone de la Fase 1 implementada.
  - **Cuando:** Se revisan los ficheros de documentación y sus enlaces desde `AGENTS.md` y `README.md`.
  - **Entonces:** Existen los documentos del alcance, todos los enlaces resuelven, `docs/ERD.md` coincide con `src/crypto_manager/models/entities.py` y la migración `238fe829d9b3`, y `docs/IMPLEMENTATION-PLAN.md` marca las fases pendientes como previstas.

- **Escenario 2: Esquema y migración inicial**
  - **Dado que:** El entorno local tiene Python 3.12+ y las dependencias instaladas.
  - **Cuando:** Se ejecuta `uv run alembic upgrade head` sobre una base SQLite nueva.
  - **Entonces:** Se crean las 17 tablas con FKs, índices, constraints únicas y `created_at`, `PRAGMA foreign_keys=ON` está activo y no existe ninguna columna `FLOAT`/`REAL`.

- **Escenario 3: Tablero funcional**
  - **Dado que:** El esquema está migrado y JupyterLab arranca en `127.0.0.1` con token.
  - **Cuando:** Se ejecuta `notebooks/dashboard.ipynb` y se usan las pestañas Operaciones, Efectivo y Documentos de `build_dashboard`.
  - **Entonces:** Las altas y correcciones usan `Decimal` y escriben `audit_log` con `before_json`/`after_json`, las cuatro pestañas de fases pendientes muestran paneles informativos sin datos simulados, y la salida de errores pasa por `redact_text`.

- **Escenario 4: Fronteras de capas**
  - **Dado que:** `pyproject.toml` contiene los 2 contratos de `import-linter`.
  - **Cuando:** Se ejecuta `uv run lint-imports`.
  - **Entonces:** Ambos contratos quedan `kept` y `0 broken`.

- **Escenario 5: Aislamiento local y de secretos**
  - **Dado que:** `.env` y `data/` contienen valores locales sensibles.
  - **Cuando:** Se comprueba `.gitignore`, la configuración de arranque de Jupyter y `RedactingFilter`.
  - **Entonces:** Git ignora `.env`, `data/`, `private_documents/` y `backups/`; el arranque documentado exige token en `127.0.0.1`; y `redact_text` sustituye credenciales por `***` en logs y mensajes de la UI.

### Casos de borde y errores

- [ ] **CB-01:** Un `float` en `OperationCreate` o en la exportación se rechaza; los importes se validan como `Decimal` o cadena.
- [ ] **CB-02:** Un documento con extensión no permitida, tamaño superior a 10 MB, cabecera mágica incoherente o nombre con `..` se rechaza sin escribir fichero ni fila.
- [ ] **CB-03:** `delete_document` sin `confirm_delete=True` lanza `DomainError` y conserva fichero y fila; con confirmación registra `before_json` y `after_json=None`.
- [ ] **CB-04:** `restore_backup` sin `confirm=True` o con un ZIP manipulado falla antes de reemplazar la base o los documentos.
- [ ] **CB-05:** Un contrato de USDC puente (USDbC) o desconocido se rechaza frente a las direcciones nativas de Circle.
- [ ] **CB-06:** Una corrección de `operations` o `cash_movements` actualiza `updated_at` y conserva el estado previo en `audit_log` (`before_json`/`after_json`).

### Huecos

Los huecos H-01 a H-07 y las consultas legales CL-01 a CL-03 están detallados en `docs/ASSUMPTIONS.md`. H-06 y H-07 están resueltos; H-01 a H-05 y CL-01 a CL-03 siguen abiertos y afectan a las fases posteriores, no a la Fase 1:

- **H-01:** Formato exacto de los extractos Revolut España (Fase 3).
- **H-02:** Cadenas con USDC, direcciones propias y bloque inicial (Fase 2).
- **H-03:** Criterio de valoración EUR y confirmación de ausencia de actividad económica (Fase 5).
- **H-04:** Tratamiento de USDC en Base y Polygon como mismo bien económico (Fase 5).
- **H-05:** Datos de contrapartes y ausencia de menores de 14 años (Fase 6 y CL-01).
- **H-06 (resuelto):** Token de acceso configurado en `.env`, fuera del control de versiones.
- **H-07 (resuelto):** `.gitignore` excluye `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/`.
- **CL-01, CL-02, CL-03:** Consultas legales sobre contrapartes, art. 33.5.e LIRPF y modelos 172/173/721; no se codifica ninguna regla automática sobre ellas hasta su respuesta.

### Documentos que mandan

- `README.md`
- `docs/CONSTITUTION.md`
- `docs/ARCHITECTURE.md`
- `docs/ERD.md`
- `docs/IMPLEMENTATION-PLAN.md`
- `docs/DEPENDENCIES.md`
- `docs/SECURITY.md`
- `docs/ZERO-COST-AUDIT.md`
- `docs/ASSUMPTIONS.md`
- `AGENTS.md`

## Plan

### Análisis de impacto

- **Archivos a modificar:**
  - `README.md`
  - `.gitignore`
- **Archivos a crear:**
  - `AGENTS.md`, `alembic.ini`, `pyproject.toml`, `requirements.txt`, `.env.example`
  - `docs/CONSTITUTION.md`, `docs/ARCHITECTURE.md`, `docs/ERD.md`, `docs/IMPLEMENTATION-PLAN.md`, `docs/DEPENDENCIES.md`, `docs/SECURITY.md`, `docs/ZERO-COST-AUDIT.md`, `docs/ASSUMPTIONS.md`, `docs/ISSUE-01-SPEC.md`
  - `migrations/env.py`, `migrations/versions/238fe829d9b3_initial_schema.py`
  - `src/crypto_manager/config/{settings,logging,constants}.py`
  - `src/crypto_manager/models/{base,types,entities}.py`
  - `src/crypto_manager/database/session.py`, `src/crypto_manager/repositories/{base,audit}.py`
  - `src/crypto_manager/operations/{errors,schemas,service}.py`
  - `src/crypto_manager/documents/service.py`, `src/crypto_manager/backup/service.py`, `src/crypto_manager/reports/exporter.py`
  - `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb`
  - `src/crypto_manager/banking/{base,revolut_statements}.py`, `src/crypto_manager/blockchain/{networks,rpc}.py`, `src/crypto_manager/reconciliation/engine.py`, `src/crypto_manager/taxation/engine.py` (esqueletos o contratos para fases posteriores)
  - `tests/conftest.py` y `tests/test_*.py` planos (70 tests)

### Diseño técnico

- `pyproject.toml`: Python `>=3.12`, dependencias y extra `dev`, 2 contratos de `import-linter`, `pytest` con `testpaths=["tests"]` y `pythonpath=["src"]`.
- `src/crypto_manager/operations/errors.py`: `ErrorKind` (`VALIDATION`, `NOT_FOUND`, `CONFLICT`, `INTEGRIDAD`, `EXTERNO`), `DomainError(ValueError)` con `code`, `kind` y `message`; `NotFoundError` hereda también de `LookupError`; `ConflictError`, `IntegrityError` y `ExternalError` quedan definidos para fases posteriores.
- `src/crypto_manager/models/types.py` y `operations/schemas.py`: `UTCDateTime` (`String(40)` ISO-8601 UTC `Z`), `dumps_json`, Pydantic v2 con rechazo de `float` y validación de signos.
- `src/crypto_manager/models/entities.py`: 17 entidades ORM con `Base.created_at`, `Numeric` y constraints de `docs/ERD.md`; `database/session.py` aporta `PRAGMA foreign_keys=ON`, `journal_mode=WAL` y `session_scope`.
- `src/crypto_manager/repositories/audit.py`: `record_audit` escribe `audit_log` con `before_json` y `after_json`; las correcciones aplican `UPDATE` con `updated_at` y conservan `raw_payload` y ficheros originales.
- `src/crypto_manager/operations/service.py`: `OperationService`, `CashService` y `AccountingService` con `Session` inyectada; `create_operation`, `update_operation`, `add_movement`, `update_movement`, `cash_balance`, `dashboard_summary` y funciones de listado/filtrado.
- `src/crypto_manager/documents/service.py`: `DocumentService.upload` con `open("xb")`, `chmod(0o600)`, cabecera mágica para PDF/JPEG/PNG, `resolve_path` contenido a `documents_dir` y `delete_document` con `confirm_delete=True`.
- `src/crypto_manager/backup/service.py` y `reports/exporter.py`: ZIP con `manifest.json` y hashes, restauración con `confirm=True` y comprobación de cabecera SQLite; CSV/XLSX con `Decimal` como texto y rechazo de `float`.
- `src/crypto_manager/ui/dashboard.py` y `notebooks/dashboard.ipynb`: `build_dashboard` construye 8 pestañas, usa `session_scope()` como raíz de composición y muestra `redact_text(str(exc))`.

### Estrategia de testing

- **Unitarios:** `pytest` sobre `models/types.py`, esquemas Pydantic, `config` y validaciones de documentos sin red.
- **Lógica de negocio:** `pytest` sobre `operations`, `documents`, `backup` y `reports` con SQLite efímero y *fakes* de `Settings`.
- **UI:** `pytest` sobre `build_dashboard` y sus callbacks con base temporal.
- **Punta a punta:** `tests/test_ui.py` y `tests/test_exports_and_backup.py` cubren el flujo completo de alta, corrección, documento, exportación y respaldo/restauración; `notebooks/dashboard.ipynb` es ejecutable en local.
- **Arquitectura:** `uv run lint-imports` (2 contratos).
- **Comando:** `uv run pytest` (70 tests) y `uv run lint-imports`.

### Riesgos y mitigaciones

- **Riesgo:** Los huecos H-01 a H-05 cambien el esquema en fases posteriores → **Mitigación:** la migración inicial fija catálogos y campos comunes; los cambios de extracto se añaden en una migración nueva en la fase correspondiente.
- **Riesgo:** Secretos o datos reales entren en el historial de git → **Mitigación:** exclusiones verificadas en `.gitignore` y filtro `RedactingFilter` probado antes de usar datos reales.
- **Riesgo:** Acoplamiento de UI con modelos o Web3 → **Mitigación:** 2 contratos de `import-linter` ejecutados con `uv run lint-imports`.

### Capas

| Archivo o ruta | Capa | Llama a |
| --- | --- | --- |
| `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb` | Presentación y raíz de composición | Servicios de `operations`, `documents`, `backup`, `reports`; `session_scope` |
| `src/crypto_manager/operations/`, `documents/`, `backup/`, `reports/` | Aplicación y reglas de negocio | `repositories/`, `models/`, `config/` |
| `src/crypto_manager/reconciliation/`, `taxation/`, `banking/`, `blockchain/` | Integraciones y módulos de fases pendientes | `config/`, `models/` (según contratos) |
| `src/crypto_manager/repositories/`, `database/`, `models/`, `migrations/` | Repositorios y modelo de datos | `config/`, `models/types.py` |
| `src/crypto_manager/config/` | Configuración y platform | `models/types.py` |

### Traducción a tests

- **Escenario 1: Documentación inicial completa** → Comprobación de concepto
- **Escenario 2: Esquema y migración inicial** → `tests/test_models.py::test_metadatos_tienen_17_tablas_con_fk_indices_y_unicidades`, `tests/test_models.py::test_utc_datetime_guarda_iso_utc_z_y_devuelve_aware_utc`, `tests/test_models.py::test_columnas_financieras_son_numeric_y_no_float`; comando `uv run alembic upgrade head`
- **Escenario 3: Tablero funcional** → `tests/test_ui.py::test_build_dashboard_devuelve_tab_con_8_pestanas_y_controles`, `tests/test_ui.py::test_callbacks_actualizacion_funcionan_con_bd_temporal`; ejecución de `notebooks/dashboard.ipynb`
- **Escenario 4: Fronteras de capas** → `uv run lint-imports` (2 contratos kept, 0 broken)
- **Escenario 5: Aislamiento local y de secretos** → `tests/test_config.py::test_env_example_existe_y_no_contiene_secretos`, `tests/test_config.py::test_redacting_filter_oculta_tokens_y_secretos_en_log`
- **CB-01** → `tests/test_operations.py::test_schemas_rechazan_float`, `tests/test_exports_and_backup.py::test_export_operations_conserva_decimal_e_ids`
- **CB-02** → `tests/test_documents.py::test_upload_rechaza_entradas_invalidas`, `tests/test_documents.py::test_upload_rechaza_tamano_superior_al_maximo`, `tests/test_documents.py::test_resolve_path_rechaza_rutas_absolutas_y_traversal`
- **CB-03** → `tests/test_documents.py::test_delete_document_exige_confirmacion_y_deja_auditoria`
- **CB-04** → `tests/test_exports_and_backup.py::test_restore_sin_confirm_falla_y_no_modifica_datos`, `tests/test_exports_and_backup.py::test_restore_rechaza_zip_manipulado_sin_destruir_datos`
- **CB-05** → `tests/test_config.py::test_valida_usdc_nativo_rechaza_bridged_y_desconocidos`
- **CB-06** → `tests/test_operations.py::test_update_operation_conserva_original_y_deja_before_after`, `tests/test_operations.py::test_cash_service_movimientos_saldo_decimal_y_auditoria`

### Comprobación de concepto

- **Documento:** `README.md`, `AGENTS.md`, `docs/CONSTITUTION.md`
  - **Tiene que decir:** qué hace la aplicación, cómo se instala y arranca JupyterLab en `127.0.0.1` con token, qué documentos responden a cada pregunta, la base jurídica declarada y el estado real de las fases.
  - **Código:** `src/crypto_manager/config/settings.py`, `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb`
- **Documento:** `docs/ARCHITECTURE.md`
  - **Tiene que decir:** capas según los 2 contratos de `import-linter`, `session_scope` como raíz de composición, nombres reales de operaciones, vocabulario previsto marcado como tal, y flujos de fases pendientes sin afirmar que existen.
  - **Código:** `pyproject.toml`, `src/crypto_manager/ui/dashboard.py`, `src/crypto_manager/operations/service.py`
- **Documento:** `docs/ERD.md`
  - **Tiene que decir:** diagrama Mermaid y 17 tablas idénticas a `entities.py` y la migración `238fe829d9b3`, `UTCDateTime`, `created_at`, precisión `Numeric`, y corrección con `UPDATE` y `audit_log` `before`/`after`.
  - **Código:** `src/crypto_manager/models/entities.py`, `migrations/versions/238fe829d9b3_initial_schema.py`
- **Documento:** `docs/IMPLEMENTATION-PLAN.md`
  - **Tiene que decir:** Fase 1 implementada y verificada (70 tests, 2 contratos, notebook ejecutable, migración sobre base limpia) y fases 2 a 6 como pendientes, con Fase 2 = Blockchain y Fase 3 = Banca.
  - **Código:** `tests/*.py`, `notebooks/dashboard.ipynb`
- **Documento:** `docs/DEPENDENCIES.md` y `docs/ZERO-COST-AUDIT.md`
  - **Tiene que decir:** versiones mínimas iguales a `pyproject.toml`, licencias, ausencia de cuenta/API key/pago, límites verificados de Revolut Open Banking, Base, Polygon y Frankfurter, y que el guardado de bloques en `sync_history` es diseño de Fase 2.
  - **Código:** `pyproject.toml`, `requirements.txt`, `.env.example`
- **Documento:** `docs/SECURITY.md`
  - **Tiene que decir:** permisos `0700`/`0600`, `RedactingFilter` para credenciales (sin redactar importes ni rutas aún), cabecera mágica solo para PDF/JPEG/PNG, baja confirmada, restauración verificada por manifiesto y cabecera SQLite, y ausencia de bloqueo RGPD implementado.
  - **Código:** `src/crypto_manager/config/logging.py`, `src/crypto_manager/documents/service.py`, `src/crypto_manager/backup/service.py`
- **Documento:** `docs/ASSUMPTIONS.md`
  - **Tiene que decir:** H-06 y H-07 resueltos, huecos H-01 a H-05 y consultas legales CL-01 a CL-03 abiertos, sin rastros del forge en la prosa.
  - **Código:** `src/crypto_manager/models/entities.py`

### Estilo

No aplica (no existe `docs/STYLE.md`; se aplica `say-it-straight` y prosa en español declarativo, sin citas de issues ni URLs del forge en `docs/`, `AGENTS.md` y `README.md`).

### Ronda 1

Configuración local, `UTCDateTime`, esquema de 17 tablas y migración `238fe829d9b3`, 2 contratos de `import-linter` y exclusiones de `.gitignore`. Verificado con `uv run alembic upgrade head` y `uv run lint-imports`.

### Ronda 2

`DomainError`, esquemas Pydantic, `record_audit`, servicios de operaciones/efectivo, documentos, exportación y respaldo/restauración. Verificado con la suite de `tests/`.

### Ronda 3

Tablero ipywidgets de 8 pestañas en `ui/dashboard.py`, `notebooks/dashboard.ipynb` y logging con `RedactingFilter`. Verificado con `tests/test_ui.py` y ejecución del cuaderno en local.

## Tasks

### Fase 1: Preparación

- [ ] **TASK-01:** Escribir la documentación previa (spec, plan y tasks de la primera tarea y los nueve documentos del alcance) y dejar los huecos y consultas legales registrados
  - **Agente:** `concept-developer`
  - **Ronda:** 0

### Fase 2: Implementación

- [ ] **TASK-02:** Crear `pyproject.toml`, `alembic.ini`, `migrations/`, configuración y logging de `src/crypto_manager/config/`, `models/types.py`, `models/entities.py` y los 2 contratos de `import-linter`
  - **Agente:** `code-developer`
  - **Ronda:** 1
- [ ] **TASK-03:** Implementar `operations/errors.py`, `schemas.py`, `service.py`, `repositories/audit.py`, `documents/service.py`, `backup/service.py` y `reports/exporter.py`, con `Decimal`, `audit_log` `before`/`after` y confirmación de borrado
  - **Agente:** `code-developer`
  - **Ronda:** 2
- [ ] **TASK-04:** Implementar `ui/dashboard.py` y `notebooks/dashboard.ipynb` como raíz de composición con `session_scope`, validación de forma y salida de errores mediante `redact_text`
  - **Agente:** `code-developer`
  - **Ronda:** 3

### Fase 3: Verificación

- [ ] **TASK-05:** Ejecutar la suite de 70 tests (`uv run pytest`), `uv run lint-imports` y `uv run alembic upgrade head`, y comprobar el cuaderno ejecutable
  - **Agente:** `code-tester`
- [ ] **TASK-06:** Al cerrar el bloque, actualizar la documentación desfasada; si no la hay, marcar la task sin editar
  - **Agente:** `concept-developer`
- [ ] **TASK-07:** Comprobar que la documentación y la spec dicen lo mismo que el código
  - **Agente:** `concept-tester`

### Fase 4: Pull request

- [ ] **TASK-08:** Generar el mensaje de commit y guardar el trozo
  - **Agente:** `orquestador`
- [ ] **TASK-09:** Pedir la revisión si la issue nombra revisores
  - **Agente:** `orquestador`
