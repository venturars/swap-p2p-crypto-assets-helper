# Mapa de capas

Este fichero recoge las decisiones estables y transversales de `swap-p2p-crypto-assets-helper`. Los detalles de cada fase (nombres de operaciones concretas, ficheros que toca y pasos de implementación) van en `docs/IMPLEMENTATION-PLAN.md`.

El proyecto es una aplicación local-first de gestión patrimonial personal en EUR y USDC, con JupyterLab e ipywidgets como interfaz, SQLite como almacén y Python 3.12+. No tiene servidor, usuarios externos ni servicios de pago.

## Mapa de capas

| Rol | Ruta o glob | Notas |
| --- | --- | --- |
| Presentación (UI) | `src/crypto_manager/ui/**`, `notebooks/**` | Tablero ipywidgets y cuadernos: validación de forma, mapeo a esquemas y presentación de resultados. Sin reglas de negocio ni acceso directo a SQLAlchemy. |
| Aplicación y servicios | `src/crypto_manager/operations/**`, `reconciliation/**`, `taxation/**`, `documents/**`, `backup/**`, `reports/**` | Orquestación, esquemas Pydantic y reglas de negocio (conciliación, FIFO, imputación temporal, auditoría, respaldo, exportación). |
| Repositorios y acceso a datos | `src/crypto_manager/repositories/**`, `database/**`, `models/**`, `migrations/**` | Repositorios, sesión SQLite, 17 entidades ORM y migraciones Alembic. |
| Integraciones aisladas | `src/crypto_manager/banking/**`, `blockchain/**` | Adaptadores de extractos Revolut y RPC on-chain de solo lectura. Exponen interfaces consumidas por los servicios; el resto del proyecto no importa Web3.py ni cabeceras RPC. |
| Shared | `src/crypto_manager/models/types.py`, `config/constants.py` | Tipos `UTCDateTime`, serialización JSON, formateo de fechas y constantes sin negocio. |
| Platform | `src/crypto_manager/config/**` | Ajustes locales (`.env`), redacción de secretos en logging y arranque de JupyterLab. |
| Raíz de composición | `notebooks/dashboard.ipynb`, `src/crypto_manager/ui/dashboard.py` | Construyen y conectan ajustes, sesión, repositorios, servicios e integraciones. |
| Pruebas | `tests/**` | Espejo de `src/crypto_manager/`: dominio, servicios, repositorios, UI, arquitectura y extremo a extremo. |

La cadena de dependencias exigida es **UI → servicios/repositorios → modelos/base de datos**, con las integraciones externas aisladas en `banking/` y `blockchain/` y sin llamadas desde los modelos hacia las capas superiores.

**Invariantes de frontera** (R-GEN-04, R-FLU-01, R-FLU-02, R-DOM-01, R-PRE-04, R-SHR-01, R-FLU-08):

1. Las dependencias apuntan solo hacia dentro y sin ciclos: `ui` → servicios (`operations`, `reconciliation`, `taxation`, `documents`, `backup`, `reports`) → `repositories`/`database`/`models`; `config` y `models/types.py` son transversales y no importan servicios ni UI.
2. `ui` no importa `models` ni `blockchain` para cálculos: recibe resultados de los servicios y muestra mensajes saneados.
3. La lógica fiscal y de conciliación no depende de Web3.py, Pandas ni del reloj del sistema; la fecha y el tipo de cambio entran por parámetro o por servicio inyectado.
4. Ningún modelo ORM cruza la frontera de UI sin mapeo a esquema Pydantic o DTO (R-FLU-03, R-INF-02).
5. Las dependencias concretas (motor SQLite, `RpcClient`, proveedor de extractos) se instancian en la raíz de composición y se inyectan a los servicios (R-FLU-08).
6. Los adaptadores externos son de solo lectura frente a bancos y blockchains; no existe código de firma, envío de transacciones ni credenciales bancarias.

## Framework

| Ruta impuesta | Rol | Restricción |
| --- | --- | --- |
| `notebooks/` | Cuadernos JupyterLab e ipywidgets | Arranque local en `127.0.0.1` con token o contraseña; sin celdas que impriman secretos ni datos personales en texto plano al exportar. |
| `src/crypto_manager/models/`, `migrations/` | Modelos SQLAlchemy 2.x y migraciones Alembic | Alembic es la única vía para cambiar el esquema; SQLite con `PRAGMA foreign_keys=ON`. |
| `src/crypto_manager/ui/` | Widgets ipywidgets | Valida forma y traduce errores a mensajes visibles; sin cálculo fiscal ni acceso directo a SQLite. |

JupyterLab y SQLAlchemy se tratan como capas exteriores: dominio y aplicación no los importan.

## Intensidad y organización

- Intensidad: `completa`. El proyecto aplica reglas de negocio (FIFO sobre lotes homogéneos, imputación al ejercicio de la entrega, idempotencia de importaciones, inmutabilidad de registros financieros, conciliación entre pagos y operaciones).
- Organización: un único paquete de dominio (`src/crypto_manager`) dividido en subdominios funcionales (`ui`, `operations`, `reconciliation`, `taxation`, `documents`, `backup`, `reports`, `repositories`, `database`, `models`, `banking`, `blockchain`, `config`), con dependencia siempre hacia `models`/`database` y sin ciclos. No se crea una carpeta `modules/` adicional.
- Nombres de archivo: `snake_case` en Python; `NN_nombre.ipynb` en `notebooks/`.
- Unidades por archivo: un servicio o conjunto de entidades relacionadas por archivo; los value objects y reglas comunes en `src/crypto_manager/models/types.py` y `operations/schemas.py`.
- Estilo de los casos de uso: funciones fábrica o clases de caso de uso con un único método `ejecutar(comando)`, todas con la misma forma (R-PAR-08). El comando es inmutable y devuelve resultado o error de dominio.

## Vocabulario de operaciones

Los nombres usan términos del negocio, no CRUD ni verbos de protocolo (R-EST-09, R-EST-10):

- `registrar_importacion` — dar de alta un lote de extracto o documentos.
- `conciliar_operacion` — vincular pagos, movimientos de efectivo y transacciones on-chain a una operación.
- `sincronizar_cadena` — leer transferencias USDC de una red con RPC de solo lectura.
- `valorar_en_euros` — convertir un importe usando un tipo de cambio con fecha y fuente.
- `calcular_lotes_fiscales` — asignar adquisiciones a transmisiones por FIFO.
- `informar_ganancias` — generar el detalle de eventos fiscales para revisión profesional.
- `archivar_documento` — guardar un justificante en almacenamiento privado con metadatos y hash.
- Verbo de lectura: `obtener` (por ejemplo `obtener_saldo`, `obtener_operaciones`, `obtener_lotes`).

## Errores de dominio

- Cómo se entregan: excepciones tipadas derivadas de `DomainError`, con `code`, `kind` y `message` (R-ERR-05).
- Dónde vive el catálogo: `src/crypto_manager/operations/errors.py` (o módulo de errores de `src/crypto_manager/operations/`), con la misma forma en todos los servicios.
- `kind` además de `VALIDATION`, `NOT_FOUND` y `CONFLICT`: `INTEGRIDAD` (vulneración de inmutabilidad, auditoría o integridad financiera) y `EXTERNO` (fallo de un adaptador, traducido por infraestructura).
- Fuera del dominio: `src/crypto_manager/ui/dashboard.py` convierte `code` en mensaje legible mediante `redact_text` sin detalles internos; `src/crypto_manager/config/logging.py` aplica `RedactingFilter` y no registra secretos ni importes de operaciones (R-ERR-12, R-ERR-04, R-ERR-16).
- Infraestructura traduce errores de SQLite, RPC y ficheros a códigos del catálogo conservando la causa; ningún fallo se silencia (R-INF-03, R-ERR-03, R-ERR-09).

## Verificación de fronteras

- Herramienta: `import-linter` (MIT, sin cuenta ni API key), configurado en `pyproject.toml` con contratos de capas sobre las rutas del mapa.
- Comando: `uv run lint-imports` (equivalente con pip: `lint-imports`). Comprueba R-GEN-04, R-DOM-01, R-PRE-04, R-SHR-01 y R-EST-02.
- Instalación y configuración: se añade como dependencia de desarrollo en la fase 1 junto con la sección `[tool.importlinter]`; `code-tester` ejecuta el comando en cada cierre.

## Flujos de datos

1. **Importación bancaria y efectivo.** El usuario exporta CSV/XLSX desde Revolut España o introduce movimientos de efectivo en un cuaderno → adaptador de `src/crypto_manager/banking/revolut_statements.py` valida cabeceras, tipos y fechas → calcula `sha256` de cada fila → caso de uso `registrar_importacion` aplica idempotencia por hash y fecha, crea `import_batches`, `bank_transactions` o `cash_movements`, y registra `audit_log`. El extracto original se conserva en `data/imports/`; nunca se sobrescribe.
2. **Sincronización on-chain.** El usuario configura direcciones propias y bloque inicial por red → `src/crypto_manager/blockchain/rpc.py` y `networks.py` consultan con Web3.py los eventos `Transfer` del contrato USDC nativo de Base y Polygon mediante RPC público HTTP de solo lectura → guarda `blockchain_transactions` y `sync_history` → los errores de red se registran sin reintentos infinitos ni exposición de claves.
3. **Registro y conciliación de operaciones.** Cada hecho patrimonial se registra en `operations` con cantidades y fechas en `Decimal`; `payments` vincula el medio de pago con `bank_transactions`, `cash_movements` o `blockchain_transactions`. `conciliar_operacion` detecta duplicados y descuadres, y emite un error de dominio antes de escribir.
4. **Valoración y fiscalidad.** `obtener_tipo_cambio` consulta `exchange_rates` (Frankfurter/BCE o introducción manual); si no hay tipo para la fecha, el caso de uso exige uno manual y no inventa un valor. `calcular_lotes_fiscales` aplica FIFO sobre `tax_lots` y genera `tax_events` por operación, con ejercicio de la entrega y gastos asociados. La salida es un informe para revisión de profesional cualificado, no una declaración.
5. **Documentos.** `archivar_documento` valida tipo por cabecera de bytes y tamaño máximo, escribe el fichero con nombre UUID bajo `private_documents/` (configurable en `Settings.documents_dir`), comprueba que la ruta resuelta permanece dentro de esa carpeta y guarda metadatos y `sha256` en `documents`.

## Decisiones y límites

| Decisión | Detalle | Límite |
| --- | --- | --- |
| Local-first y €0 recurrente | Todo se ejecuta en el equipo del usuario; SQLite y ficheros en `data/`. Sin SaaS, sin base de datos hosted, sin almacenamiento cloud. | Los RPC públicos no garantizan disponibilidad ni historial de bloques ilimitado; se permite configurar otro RPC público o un nodo local. |
| Revolut sin Open Banking | Importación manual de CSV/XLSX. El acceso Open Banking de Revolut exige TPP regulado con certificado eIDAS/OBIE; no es aplicable al uso personal sin licencia. | No se almacenan credenciales bancarias ni se automatiza el acceso a Revolut. |
| Precisión monetaria | `Decimal` en todos los importes y cantidades; redondeo explícito y documentado por operación. Nunca `float` para valores financieros. | Los tipos de cambio son referencias diarias, no cotizaciones en tiempo real; para fiscalidad se verifica la fuente oficial. |
| Auditoría e inmutabilidad | Los registros financieros originales no se borran ni se editan: las correcciones se registran como asientos nuevos y se ligan al original; `audit_log` es solo de inserción. | La supresión de datos personales se resuelve con bloqueo y conservación de los registros exigidos fiscalmente, previa confirmación explícita y revisión profesional. |
| USDC multired | Un mismo `asset` USDC con despliegues distintos en `tokens` por `chain_id` y dirección nativa de Circle. | Tratamiento fiscal de USDC como mismo bien económico: pendiente de confirmación del titular y del asesor (ver `docs/ASSUMPTIONS.md`). |
| Alcance fiscal | Cálculo orientativo de ganancias y pérdidas patrimoniales del IRPF con FIFO, gastos e imputación por entrega. | La aplicación no presenta declaraciones ni modelos 172/173/721 y no sustituye a un profesional cualificado. |
| Privacidad | Sin envío de datos a IA externa ni a terceros; solo consultas anonymous a RPC públicos y, si se activa, a Frankfurter para pares de divisas y fechas. | Sin certificación legal de cumplimiento; `docs/SECURITY.md` y `docs/CONSTITUTION.md` son orientativos en materia de protección de datos. |

## Excepciones y decisiones

| Fecha | Regla | Decisión | Motivo |
| --- | --- | --- | --- |
| 2026-12-25 | R-EST-01 | `notebooks/dashboard.ipynb` y `src/crypto_manager/ui/dashboard.py` actúan como raíz de composición | JupyterLab es la interfaz principal; la construcción del tablero recibe ajustes y servicios concretos sin que la lógica de negocio conozca la UI. |
| 2026-12-25 | R-INF-01 | Adaptadores de importación, RPC y FX implementan puertos de aplicación | Permite pruebas unitarias y de aplicación con *fakes* en memoria y sin red. |
