## Spec

> Estado: **Borrador** · Creada: 2026-12-25 · Aprobada: —

Este documento recoge la spec, el plan y las tasks de la primera tarea, siguiendo las plantillas de `issue-spec`. El alcance cubre la documentación técnica previa y la fase 1 del plan (`docs/IMPLEMENTATION-PLAN.md`): fundación del proyecto, esquema SQLite versionado y notebook funcional en JupyterLab. El resto de fases se abren en tareas posteriores. Las rutas de diseño se corresponden con el árbol `src/crypto_manager/` y `migrations/` según el mapa vigente de `docs/ARCHITECTURE.md`.

### Metadata

- **Componente(s) Afectado(s):** `docs/`, `AGENTS.md`, `README.md`, `src/crypto_manager/ui`, `src/crypto_manager/operations`, `src/crypto_manager/repositories`, `src/crypto_manager/database`, `src/crypto_manager/models`, `src/crypto_manager/config`, `migrations/`, `notebooks/`, `tests/`, `pyproject.toml`
- **Impacto:** Alto

### Requerimientos funcionales

- [ ] **RF-01:** Crear los documentos `docs/ARCHITECTURE.md`, `docs/ERD.md`, `docs/IMPLEMENTATION-PLAN.md`, `docs/DEPENDENCIES.md`, `docs/SECURITY.md`, `docs/ZERO-COST-AUDIT.md`, `docs/ASSUMPTIONS.md`, `docs/CONSTITUTION.md`, `AGENTS.md` y `README.md`, con el contenido descrito en `docs/IMPLEMENTATION-PLAN.md` y los huecos de `docs/ASSUMPTIONS.md`.
- [ ] **RF-02:** Instalar el proyecto en local con Python 3.12+, `uv` o `pip`, y las dependencias de `docs/DEPENDENCIES.md`, sin cuenta, API key ni pago.
- [ ] **RF-03:** Crear el esquema SQLite de las 17 tablas de `docs/ERD.md` con `Alembic`, incluidos FKs, índices, constraints únicas, columnas `NUMERIC` para importes y cantidades, y `PRAGMA foreign_keys=ON` en cada conexión.
- [ ] **RF-04:** Permitir registrar y leer una operación desde el cuaderno `notebooks/dashboard.ipynb` mediante widgets de `ipywidgets`, con `audit_log` de solo inserción y manejo de errores de dominio.
- [ ] **RF-05:** Verificar las fronteras de capas con `import-linter` mediante `uv run lint-imports`, según el mapa de `docs/ARCHITECTURE.md`.
- [ ] **RF-06:** Mantener excluidos `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/` del control de versiones en `.gitignore`.
- [ ] **RF-07 (DP-01; RGPD 5):** Asignar una finalidad documentada a cada campo de datos personales, recoger solo los campos necesarios y fijar la política de conservación y bloqueo de `docs/ERD.md`.
- [ ] **RF-08 (DP-02; RGPD 6):** Declarar en `docs/CONSTITUTION.md` la base jurídica del tratamiento local del titular; los datos de contrapartes quedan sujetos a la consulta legal CL-01 y no se amplían campos hasta resolverla.
- [ ] **RF-09 (DP-09; RGPD 25):** Aplicar valores por defecto restrictivos: sin IBAN completo, sin NIF de contrapartes, permisos `0700` en `data/` y sin telemetría.
- [ ] **RF-10 (DP-11; RGPD 32, LOPDGDD 5):** Impedir que los logs y los cuadernos contengan secretos, tokens, IBAN completos ni importes de operaciones, y conservar copia local verificada y restaurable para guardarla en un medio cifrado bajo control del titular.
- [ ] **RF-11 (DP-12; RGPD 33, RGPD 34):** Registrar altas, rectificaciones, bloqueos y exportaciones en `audit_log`, de solo inserción, sin secretos.
- [ ] **RF-12 (DP-13; LOPDGDD 32):** Bloquear los datos personales antes de destruirlos al terminar el plazo fiscal, tras confirmación explícita del titular.

### Requerimientos no funcionales (límites)

- [ ] **RNF-01:** Coste recurrente €0/mes; sin SaaS, sin base de datos hosted, sin almacenamiento cloud y sin envío de datos a IA externa (`docs/ZERO-COST-AUDIT.md`).
- [ ] **RNF-02:** JupyterLab solo en `127.0.0.1` con token o contraseña; sin `--no-token`, `--ip=0.0.0.0` ni `--allow-root`.
- [ ] **RNF-03:** Aritmética exacta con `Decimal`; ningún campo financiero usa `float` o `REAL`.
- [ ] **RNF-04:** Inmutabilidad de registros financieros originales; las correcciones crean asientos nuevos y `audit_log` solo admite inserción.
- [ ] **RNF-05:** Dominio sin entrada/salida ni frameworks; integraciones aisladas tras puertos y de solo lectura; dependencias concretas solo en la raíz de composición.
- [ ] **RNF-06:** Sin credenciales bancarias, sin Open Banking, sin claves privadas ni envío de transacciones on-chain.
- [ ] **RNF-07:** La fiscalidad se calcula como información para revisión profesional; la aplicación no presenta declaraciones ni modelos 172/173/721.

### Criterios de aceptación

- **Escenario 1: Documentación inicial completa**
  - **Dado que:** El repositorio contiene solo `LICENSE`, `README.md` y la configuración de APM.
  - **Cuando:** Se revisan los ficheros creados y sus enlaces desde `AGENTS.md` y `README.md`.
  - **Entonces:** Existen los diez documentos del alcance, todos los enlaces resuelven a ficheros presentes, `docs/ERD.md` incluye el diagrama Mermaid y las 17 tablas con tipos `Decimal`, índices, FKs y constraints únicas, y los huecos aparecen recogidos en `docs/ASSUMPTIONS.md`.

- **Escenario 2: Esquema y migración inicial**
  - **Dado que:** El entorno local tiene Python 3.12+ y las dependencias instaladas.
  - **Cuando:** Se ejecuta `alembic upgrade head` sobre una base SQLite nueva.
  - **Entonces:** Se crean las 17 tablas, las claves foráneas y las constraints únicas declaradas en `docs/ERD.md`, `PRAGMA foreign_keys=ON` está activo y los campos monetarios tienen tipo `NUMERIC`.

- **Escenario 3: Registro y lectura desde el cuaderno**
  - **Dado que:** El esquema está migrado y JupyterLab arranca en `127.0.0.1` con token.
  - **Cuando:** Se ejecuta `notebooks/dashboard.ipynb` y se registra una operación con importe en `Decimal` a través de los widgets.
  - **Entonces:** La operación se lee desde la tabla, existe un asiento en `audit_log`, la salida no muestra secretos y el flujo funciona sin conexión a servicios externos.

- **Escenario 4: Fronteras de capas**
  - **Dado que:** `pyproject.toml` contiene los contratos de `import-linter` del mapa de capas.
  - **Cuando:** Se ejecuta `uv run lint-imports`.
  - **Entonces:** El comando termina sin incumplimientos de los contratos de capas definidos en `docs/ARCHITECTURE.md`.

- **Escenario 5: Aislamiento local y de secretos**
  - **Dado que:** `.env` y `data/` contienen valores de prueba sensibles.
  - **Cuando:** Se comprueba `.gitignore`, la configuración de arranque de Jupyter y los registros de logging.
  - **Entonces:** Git ignora `.env` y `data/`, el arranque documentado exige token en `127.0.0.1` y ni los logs ni los cuadernos contienen tokens, IBAN completos ni importes de operaciones.

### Casos de borde y errores

- [ ] **CB-01:** Un importe con coma decimal o valor no numérico devuelve error `VALIDATION` y no escribe en `operations` ni en `audit_log`.
- [ ] **CB-02:** Una operación duplicada por `hash_canonical` dentro del mismo `origen` devuelve `CONFLICT` y conserva la fila original.
- [ ] **CB-03:** Una inserción con `bank_transaction_id` inexistente falla por clave foránea y la transacción se revierte sin dejar asiento de auditoría.
- [ ] **CB-04:** Un intento de `UPDATE` o `DELETE` sobre registros financieros originales o `audit_log` se rechaza en la capa de aplicación y no altera las filas.
- [ ] **CB-05:** Falta `FORGE_TOKEN` para publicar la spec en el forge: se entrega `docs/ISSUE-01-SPEC.md` y se registra el hueco H-06 en `docs/ASSUMPTIONS.md`.

### Huecos

Los huecos H-01 a H-07 y las consultas legales CL-01 a CL-03 están detallados en `docs/ASSUMPTIONS.md`. Los que afectan a la fase 1 son:

- **H-06:** Falta `FORGE_TOKEN` para leer la issue, publicar la spec y gestionar la PR con `delivery-workflow`.
- **H-07 (resuelto en el árbol actual):** `.gitignore` ya excluye `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/`; solo queda mantener la exclusión en fases posteriores.
- **H-01, H-02, H-03, H-04, H-05:** Bloquean las fases 2 a 5, no la fase 1.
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
  - `AGENTS.md`
  - `docs/CONSTITUTION.md`
  - `docs/ARCHITECTURE.md`
  - `docs/ERD.md`
  - `docs/IMPLEMENTATION-PLAN.md`
  - `docs/DEPENDENCIES.md`
  - `docs/SECURITY.md`
  - `docs/ZERO-COST-AUDIT.md`
  - `docs/ASSUMPTIONS.md`
  - `docs/ISSUE-01-SPEC.md`
  - `pyproject.toml`
  - `src/crypto_manager/config/settings.py`, `src/crypto_manager/config/logging.py`, `src/crypto_manager/config/constants.py`
  - `src/crypto_manager/models/types.py`
  - `src/crypto_manager/operations/errors.py`, `src/crypto_manager/operations/schemas.py`, `src/crypto_manager/models/entities.py`
  - `migrations/` (Alembic), `src/crypto_manager/database/session.py`
  - `src/crypto_manager/operations/service.py`, `src/crypto_manager/reconciliation/engine.py`, `src/crypto_manager/taxation/engine.py`
  - `src/crypto_manager/repositories/base.py`, `src/crypto_manager/repositories/audit.py`
  - `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb`
  - `tests/domain/`, `tests/application/`, `tests/infrastructure/`, `tests/presentation/`, `tests/e2e/`, `tests/architecture/`

### Diseño técnico

- `pyproject.toml`: Python `>=3.12`, dependencias de `docs/DEPENDENCIES.md`, sección `[tool.importlinter]` con contratos sobre las rutas de `docs/ARCHITECTURE.md` y configuración de `pytest`.
- `src/crypto_manager/operations/errors.py`: `DomainError` con `code`, `kind` (`VALIDATION`, `NOT_FOUND`, `CONFLICT`, `INTEGRIDAD`, `EXTERNO`) y catálogo de códigos estables.
- `src/crypto_manager/models/types.py` y `src/crypto_manager/operations/schemas.py`: validación y aritmética `Decimal`, sin `float`.
- `src/crypto_manager/models/entities.py`: 17 entidades SQLAlchemy 2.x inmutables en sus campos financieros, con `Numeric(precision, scale)` y constraints de `docs/ERD.md`.
- `src/crypto_manager/repositories/` y `database/session.py`: acceso a datos, `audit_log` de solo inserción, traducción de errores de SQLite a códigos de dominio conservando la causa; `migrations/env.py` gestiona Alembic.
- `src/crypto_manager/operations/service.py`: `OperationService`, `AccountingService` y `CashService` como casos de uso de registro y lectura, con esquemas Pydantic inmutables.
- `src/crypto_manager/ui/dashboard.py` y `notebooks/dashboard.ipynb`: raíz de composición que instancia ajustes, sesión, repositorios y servicios, valida forma y traduce errores mediante `redact_text`.

### Estrategia de testing

- **Unitarios:** `pytest` sobre funciones y tipos de `src/crypto_manager/models/types.py` y reglas de negocio, sin dobles.
- **Lógica de negocio:** `pytest` sobre `operations`, `reconciliation` y `taxation` con *fakes* en memoria de los repositorios; una prueba por regla nueva y una por cada código de error esperado (`VALIDATION`, `CONFLICT`, `INTEGRIDAD`).
- **UI:** contrato de `src/crypto_manager/ui/dashboard.py` con los servicios sustituidos por *stubs*; validación de forma y traducción de errores.
- **Punta a punta:** `tests/e2e/test_fundacion_notebook.py` ejecuta el flujo de `notebooks/dashboard.ipynb` sobre SQLite efímero.
- **Comando:** `uv run pytest` y `uv run lint-imports` (verificación de fronteras declarada en `docs/ARCHITECTURE.md`).

### Riesgos y mitigaciones

- **Riesgo:** Los huecos H-01 a H-05 cambien el esquema después de la migración inicial → **Mitigación:** la fase 1 solo fija catálogos y campos comunes; los campos específicos de extracto se añaden en una migración nueva en la fase 2.
- **Riesgo:** Secretos o datos reales entren en el historial de git → **Mitigación:** verificar las exclusiones ya presentes en `.gitignore` y probar el filtro de logging antes de usar datos reales.
- **Riesgo:** La verificación de fronteras se posponga y permita acoplamiento → **Mitigación:** `import-linter` se configura en TASK-02 y se ejecuta desde la primera ronda de código.

### Capas

| Archivo o ruta | Capa | Llama a |
| --- | --- | --- |
| `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb` | Presentación y raíz de composición | Servicios de `operations`, `documents`, `taxation` |
| `src/crypto_manager/operations/`, `reconciliation/`, `taxation/`, `documents/`, `backup/`, `reports/` | Aplicación y reglas de negocio | `repositories/`, `models/`, integraciones por interfaz |
| `src/crypto_manager/repositories/`, `database/`, `models/`, `migrations/` | Repositorios y modelo de datos | `config/`, `models/types.py` |
| `src/crypto_manager/banking/`, `blockchain/` | Integraciones aisladas | `config/`, `models/` |
| `src/crypto_manager/models/types.py`, `config/constants.py` | Shared | Ninguna |
| `src/crypto_manager/config/` | Platform | Shared |

### Traducción a tests

- **Escenario 1: Documentación inicial completa** → Comprobación de concepto
- **Escenario 2: Esquema y migración inicial** → `tests/infrastructure/test_migrations.py::test_alembic_upgrade_crea_17_tablas_y_constraints`
- **Escenario 3: Registro y lectura desde el cuaderno** → `tests/e2e/test_fundacion_notebook.py::test_registrar_y_leer_operacion`
- **Escenario 4: Fronteras de capas** → `uv run lint-imports` → `tests/architecture/test_boundaries.py::test_import_linter_sin_incumplimientos`
- **Escenario 5: Aislamiento local y de secretos** → `tests/infrastructure/test_gitignore_y_logging.py::test_secretos_y_datos_fuera_de_git_y_logs`
- **CB-01** → `tests/application/test_registrar_operacion.py::test_importe_invalido_devuelve_validation`
- **CB-02** → `tests/application/test_registrar_operacion.py::test_hash_duplicado_devuelve_conflict`
- **CB-03** → `tests/infrastructure/test_repositories.py::test_fk_inexistente_revierte_transaccion`
- **CB-04** → `tests/infrastructure/test_migrations.py::test_originales_y_audit_log_solo_insercion`
- **CB-05** → Comprobación de concepto

### Comprobación de concepto

- **Documento:** `README.md`, `AGENTS.md`, `docs/CONSTITUTION.md`
  - **Tiene que decir:** qué hace la aplicación, cómo se instala y se arranca JupyterLab en `127.0.0.1` con token, qué documentos responden a cada pregunta y el estado de las fases.
  - **Código:** `src/crypto_manager/config/settings.py`, `src/crypto_manager/ui/dashboard.py`
- **Documento:** `docs/ARCHITECTURE.md`
  - **Tiene que decir:** las capas, los invariantes de frontera, los flujos de datos, la herramienta `import-linter` y su comando, y el verbo de lectura `obtener`.
  - **Código:** `pyproject.toml`, `src/crypto_manager/ui/dashboard.py`
- **Documento:** `docs/ERD.md`
  - **Tiene que decir:** el diagrama Mermaid, las 17 tablas con tipos `Decimal`, índices, FKs y constraints únicas, y la política de no borrar registros financieros originales.
  - **Código:** `src/crypto_manager/models/entities.py`, `migrations/`
- **Documento:** `docs/IMPLEMENTATION-PLAN.md`
  - **Tiene que decir:** las fases 1 a 6 en orden, con entregables, criterios de aceptación y tests, siendo la fase 1 fundación más notebook funcional.
  - **Código:** `notebooks/dashboard.ipynb`
- **Documento:** `docs/DEPENDENCIES.md` y `docs/ZERO-COST-AUDIT.md`
  - **Tiene que decir:** licencia, versión mínima, propósito y ausencia de cuenta, API key y pago de cada dependencia e integración, con los límites verificados de Revolut Open Banking, Base, Polygon y Frankfurter.
  - **Código:** `pyproject.toml`, `requirements.txt`
- **Documento:** `docs/SECURITY.md`
  - **Tiene que decir:** arranque local con token, almacenamiento privado de documentos, validación de tipo y tamaño, path traversal, sin secretos en logs ni cuadernos, backups, confirmación de borrado, auditoría, read-only blockchain, sin credenciales bancarias, prohibición de IA externa y criterio RGPD/LOPDGDD orientativo.
  - **Código:** `src/crypto_manager/config/logging.py`, `.gitignore`
- **Documento:** `docs/ASSUMPTIONS.md`
  - **Tiene que decir:** los huecos H-01 a H-07, las consultas legales CL-01 a CL-03 y las fuentes oficiales verificadas, sin presentar los huecos como decisiones cerradas.
  - **Código:** `src/crypto_manager/models/entities.py`

### Estilo

No aplica (no existe `docs/STYLE.md`; se aplica `say-it-straight` y prosa en español declarativo, sin citas de issues ni URLs del forge en `docs/`, `AGENTS.md` y `README.md`).

### Ronda 1

Fundación del proyecto, configuración, dominio base y esquema SQLite versionado. Incluye los contratos de `import-linter` y las entradas de `.gitignore`. Entrega verificable: `alembic upgrade head` y `uv run lint-imports`.

### Ronda 2

Puertos, repositorios SQLAlchemy y casos de uso `registrar_operacion` y `obtener_operaciones`, con fachada de aplicación y traducción de errores. Entrega verificable: tests unitarios y de integración de aplicación e infraestructura.

### Ronda 3

Presentación ipywidgets en `src/crypto_manager/ui/dashboard.py`, `notebooks/dashboard.ipynb` y filtro de logging sin secretos. Entrega verificable: el cuaderno registra y lee una operación con asiento en `audit_log` y sin exponer secretos.

## Tasks

### Fase 1: Preparación

- [ ] **TASK-01:** Escribir la documentación previa (spec, plan y tasks de la primera tarea y los nueve documentos del alcance) y dejar los huecos y consultas legales registrados
  - **Agente:** `concept-developer`
  - **Ronda:** 0

### Fase 2: Implementación

- [ ] **TASK-02:** Mantener `pyproject.toml`, `.gitignore`, `src/crypto_manager/config/` y `src/crypto_manager/models/types.py`, añadir los contratos de `import-linter` y verificar los 17 modelos SQLAlchemy con la migración inicial de Alembic en `migrations/`
  - **Agente:** `code-developer`
  - **Ronda:** 1
- [ ] **TASK-03:** Implementar puertos, repositorios SQLAlchemy, fachada y casos de uso `registrar_operacion` y `obtener_operaciones`, con inmutabilidad de originales, `audit_log` y traducción de errores de dominio
  - **Agente:** `code-developer`
  - **Ronda:** 2
- [ ] **TASK-04:** Implementar `src/crypto_manager/ui/dashboard.py` y `notebooks/dashboard.ipynb` como raíz de composición, con validación de forma, mensajes de error legibles y salida sin secretos
  - **Agente:** `code-developer`
  - **Ronda:** 3

### Fase 3: Verificación

- [ ] **TASK-05:** Escribir y ejecutar la suite completa de la fase 1 (`uv run pytest` y `uv run lint-imports`), cubriendo los escenarios y casos de borde de la spec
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
