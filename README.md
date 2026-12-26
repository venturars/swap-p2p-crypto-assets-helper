# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar activos fiat en euros y criptoactivos personales, justificantes y fiscalidad orientativa del IRPF español. **Coste recurrente: €0/mes.** Sin credenciales bancarias, sin claves privadas, sin envío de transacciones, sin servicios de pago y sin envío de datos a IA externa.

Interfaz principal: JupyterLab con ipywidgets. Stack: Python 3.12+, SQLAlchemy 2.x, SQLite, Alembic, Pydantic, python-dotenv, requests, Web3.py, pycryptodome, openpyxl, Pandas (reservada para informes), Ruff, Pytest e import-linter. Todas las dependencias son open source y están fijadas con versiones exactas en `pyproject.toml`, `requirements.txt` y `uv.lock`.

## Requisitos

- Python 3.12 o superior.
- `uv` para instalar y ejecutar el entorno local.

## Arranque local

```bash
cp .env.example .env          # ajusta solo las variables que necesites; .env no se versiona
uv sync --extra dev
uv run alembic upgrade head   # base nueva; para una base existente, ver el paso previo
uv run python -m crypto_manager.ui.launcher
```

**Base existente sin tabla `alembic_version`** (`data/app.db` anterior a las migraciones). Haz estos pasos en este orden y no abras el lanzador ni ningún cuaderno antes de terminar: `ensure_schema` ejecuta `create_all` y crearía `wallet_networks` y `wallet_tokens` sin migrar, lo que hace fallar la migración `f3a8c1d5e902`.

1. Copia la base con `BackupService.create_backup`.
2. Marca la base como la revisión anterior a la unificación de carteras: `uv run alembic stamp d4e7b91c3a20`.
3. Aplica las migraciones pendientes: `uv run alembic upgrade head`, que ejecuta `f3a8c1d5e902` (fusión de carteras; la migración no lee `.env`).
4. Solo entonces, arranca el lanzador. Al construir el tablero (`build_dashboard`), `WalletService.register_default_wallets` siembra desde `.env` las carteras que aún no existen; el cuaderno `wallet_registry` no siembra.

Mientras la base no esté sellada y migrada, `ensure_schema` (RF-22) no crea ni altera tablas: si tiene tablas y no tiene `alembic_version`, falla con `SchemaError` de código `BASE_SIN_VERSION`; si su versión no es la cabeza `f3a8c1d5e902`, falla con `BASE_SIN_MIGRAR`. Así el lanzador y los cuadernos no pueden crear `wallet_networks` ni `wallet_tokens` antes de la migración. Una base vacía recibe el esquema y se sella con la cabeza.

Las pruebas usan bases temporales y nunca tocan `data/app.db`.

El lanzador sirve `src/crypto_manager/ui/` como raíz de JupyterLab y abre el cuaderno principal de esa carpeta **solo en `127.0.0.1`**. Lee `JUPYTER_TOKEN` de `.env` (si no existe, genera un token aleatorio y lo guarda en `.env` con permisos `0600`, sin imprimirlo) y abre el navegador.

Los cuadernos de `src/crypto_manager/ui/` son la interfaz interactiva, hecha con JupyterLab e ipywidgets sobre ese servidor local con token. Las carteras se dan de alta, se editan y se dan de baja en `wallet_registry.ipynb`, sin consultar la red; la sincronización es una acción aparte del explorador de carteras. Delegan el cálculo en los servicios: no acceden directamente a modelos ORM ni a Web3, no piden credenciales ni claves privadas y presentan datos reales de la base local. Desde ellos se pueden lanzar sincronizaciones de solo lectura contra los RPC configurados, con puntos de control propios y sin envío de transacciones.

La base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`, fuera del control de versiones y con permisos `0700` en directorios y `0600` en ficheros. `SYNC_ON_STARTUP` está reservado y hoy no activa ninguna tarea; la sincronización on-chain se lanza desde los cuadernos.

## Configuración en `.env`

| Variable                                                                               | Uso                                                                                                                                                                                  |
| -------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `DATABASE_URL`, `DOCUMENTS_DIR`, `BACKUP_DIR`                                          | Rutas locales de la BD, documentos y copias.                                                                                                                                         |
| `JUPYTER_TOKEN`, `jupyter_port` (`JUPYTER_PORT`)                                       | Token y puerto del servidor local; el token nunca se muestra en celdas ni logs.                                                                                                      |
| `DEFAULT_COMMISSION_PCT`                                                               | Comisión global por defecto (`0.025` = 2,5 %), sustituible por operación.                                                                                                            |
| `FX_API_BASE_URL`, `FX_RATE_SOURCE`, `FX_RATE_PROVIDER`                                | Tipos EUR/USD de Frankfurter/BCE, gratuitos y sin clave; se cachean en `exchange_rates`.                                                                                             |
| `OWN_WALLET_ADDRESSES`, `INITIAL_CHAIN_IDS`                                            | Direcciones públicas propias y redes iniciales (`8453`, `137`), editables sin tocar código.                                                                                          |
| `CHAIN_SYNC_START_DATE`                                                                | Fecha de inicio de la sincronización on-chain en formato `AAAA-MM-DD`. Sin valor por defecto: si falta o está mal formada, la sincronización no se ejecuta y se informa al lanzarla. |
| `BASE_RPC_URL`, `POLYGON_RPC_URL`                                                      | Endpoints RPC de solo lectura de Base y Polygon PoS; se pueden cambiar por otro público o por un nodo local.                                                                         |
| `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_REDIRECT_URL` | Lectura AIS autónoma de Revolut (opcional; ver abajo). La clave RSA queda fuera del repositorio.                                                                                     |
| `TAX_REPURCHASE_RULE`                                                                  | `allow_loss` (por defecto) o `defer_loss`; política fiscal de recompra con pérdidas.                                                                                                 |

### Lectura autónoma de Revolut (€0/mes)

`EnableBankingProvider` lee Revolut Personal España mediante Open Banking PSD2 sin descargar extractos, sin scraping y sin guardar credenciales del banco. Enable Banking es un AISP registrado ante FIN-FSA y su modalidad de **cuentas vinculadas propias** es gratuita, no exige contrato ni certificado eIDAS propio.

1. Crea cuenta en <https://enablebanking.com/cp> y registra una aplicación `PRODUCTION` subiendo un certificado propio (`openssl genrsa -out private.key 4096` y `openssl req -new -x509 -days 365 -key private.key -out public.crt ...`). Guarda `private.key` fuera del repositorio.
2. Activa la aplicación en modo restringido con _Activate by linking accounts_ vinculando tu cuenta Revolut ES.
3. Añade a `.env`: `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH=/ruta/absoluta/private.key` y `ENABLEBANKING_REDIRECT_URL=http://127.0.0.1:8888/`.
4. Desde los cuadernos de `src/crypto_manager/ui/`, lanza el flujo de autorización: se abre la URL SCA; tras autorizar, se introduce el `code` que devuelve la redirección y se completa la sincronización.

Límites PSD2 verificados: consentimiento hasta 180 días, 4 lecturas en segundo plano por cuenta y endpoint cada 24 h y, pasada la ventana inicial de consentimiento, Revolut limita el historial a 90 días. Para años anteriores, sincroniza justo tras renovar el consentimiento o conserva los extractos exportados como respaldo.

## Capacidades implementadas

- **Operaciones y efectivo**: alta, filtros, corrección auditada (`before`/`after`), importes `Decimal`, saldo de caja.
- **Documentos**: subida validada (extensión, tamaño, cabecera mágica), SHA-256, nombre interno único, vista previa/descarga, baja con confirmación explícita.
- **Banca**: `EnableBankingProvider` de solo lectura con JWT RS256, paginación, idempotencia por huella y `audit_log`; contrato `BankProvider` preparado para otros proveedores.
- **Carteras**: dos direcciones propias sembradas desde `.env` en Base y Polygon PoS y gestionables en `wallet_registry.ipynb` (alias, redes y tokens seguidos; baja con bloqueo hasta el sexto año natural posterior, criterio prudencial de cuatro años legales y dos de margen, sin invocar RGPD 6.1.c ni 17.3.b como obligación, y purga explícita). La sincronización lee en solo lectura los eventos `Transfer` de USDC desde `CHAIN_SYNC_START_DATE`, de forma histórica e incremental, con puntos de control confirmados por lote y por red, y los cuadernos muestran los datos reales. Una cartera puede sincronizarse por separado desde el bloque 0, con su propio punto de control. Un envío entre carteras propias se guarda una sola vez y no altera los saldos. No firma ni envía transacciones.
- **Valoración**: tipo EUR/USD de Frankfurter (BCE) cacheado con fecha y fuente, comisión global 2,5 % o individual por operación, cálculo exacto en `Decimal`.
- **Respaldos y exportación**: copia ZIP verificada por manifiesto SHA-256 de BD y documentos, restauración con confirmación, exportación CSV/XLSX.
- **Calidad**: 360 tests, Ruff (linter y formateador), `import-linter` y migraciones Alembic versionadas.

El estado detallado por fase está en [docs/status.md](docs/status.md).

## Comprobaciones

```bash
uv run ruff check .            # linter
uv run ruff format --check .   # formateador
uv run lint-imports            # 2 contratos de fronteras, 0 incumplimientos
uv run pytest                  # 360 tests
uv run alembic upgrade head    # 5 migraciones sobre base limpia
uv run alembic check           # esquema igual a los modelos
```

## Documentación

- [docs/CONSTITUTION.md](docs/CONSTITUTION.md) — objetivo, alcance, principios y datos personales.
- [AGENTS.md](AGENTS.md) — mapa de documentos y comandos para quien trabaja en el repositorio.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — capas, invariantes, flujos y verificación de fronteras.
- [docs/ERD.md](docs/ERD.md) — diagrama entidad-relación, 19 tablas, 5 migraciones y finalidad de datos personales.
- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — fases 1 a 6, criterios de aceptación y tests.
- [docs/SECURITY.md](docs/SECURITY.md) — seguridad, privacidad y criterio RGPD/LOPDGDD orientativo.
- [docs/tree.md](docs/tree.md) — estructura del proyecto.
- [docs/status.md](docs/status.md) — estado de las fases y decisiones cerradas.

La aplicación **no genera ni presenta declaraciones fiscales** ni modelos 172, 173 o 721. Prepara información trazable para revisión de un profesional cualificado.
