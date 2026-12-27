# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar activos fiat en euros y criptoactivos personales, justificantes y fiscalidad orientativa del IRPF español. **Coste recurrente: €0/mes.** Sin credenciales bancarias, sin claves privadas, sin envío de transacciones, sin servicios de pago y sin envío de datos a IA externa.

## Requisitos

- Python 3.12 o superior.
- `uv` para instalar y ejecutar el entorno local.

## Arranque local

```bash
cp .env.example .env          # ajusta solo las variables que necesites; .env no se versiona
uv sync --extra dev
uv run alembic upgrade head   # base nueva; una base anterior a las migraciones, ver docs/status.md
uv run python -m crypto_manager.ui.launcher
```

El lanzador sirve `src/crypto_manager/ui/` como raíz de JupyterLab y abre el cuaderno principal de esa carpeta **solo en `127.0.0.1`**. Lee `JUPYTER_TOKEN` de `.env` (si no existe, genera un token aleatorio y lo guarda en `.env` con permisos `0600`, sin imprimirlo) y abre el navegador.

Los cuadernos de `src/crypto_manager/ui/` son la interfaz interactiva. La base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`.

## Configuración en `.env`

| Variable                                                                               | Uso                                                                                                                                                                                  |
| -------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `DATABASE_URL`, `DOCUMENTS_DIR`, `BACKUP_DIR`                                          | Rutas locales de la BD, documentos y copias.                                                                                                                                         |
| `JUPYTER_TOKEN`, `jupyter_port` (`JUPYTER_PORT`)                                       | Token y puerto del servidor local; el token nunca se muestra en celdas ni logs.                                                                                                      |
| `DEFAULT_COMMISSION_PCT`                                                               | Comisión global por defecto (`0.025` = 2,5 %), sustituible por operación.                                                                                                            |
| `FX_API_BASE_URL`, `FX_RATE_SOURCE`, `FX_RATE_PROVIDER`, `USD_STABLECOIN_SYMBOLS`      | Fuente del tipo EUR/USD para valorar saldos en EUR (`frankfurter` con caché en `exchange_rates`, o `manual` leyendo solo esa tabla) y símbolos de stablecoins USD con paridad 1:1. |
| `RPC_MAX_BLOCK_RANGE`                                                                  | Lotes máximos de `eth_getLogs`; el cliente reduce el rango si el proveedor anuncia un tope menor.                                                                               |
| `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_REDIRECT_URL` | Lectura AIS autónoma de Revolut (opcional; ver abajo). La clave RSA queda fuera del repositorio.                                                                                     |
| `TAX_REPURCHASE_RULE`                                                                  | `allow_loss` (por defecto) o `defer_loss`; política fiscal de recompra con pérdidas.                                                                                                 |

### Lectura autónoma de Revolut (€0/mes)

`EnableBankingProvider` lee Revolut Personal España mediante Open Banking PSD2 sin descargar extractos, sin scraping y sin guardar credenciales del banco. Enable Banking es un AISP registrado ante FIN-FSA y su modalidad de **cuentas vinculadas propias** es gratuita, no exige contrato ni certificado eIDAS propio.

1. Crea cuenta en <https://enablebanking.com/cp> y registra una aplicación `PRODUCTION` subiendo un certificado propio (`openssl genrsa -out private.key 4096` y `openssl req -new -x509 -days 365 -key private.key -out public.crt ...`). Pega el certificado completo en formato PEM, con `-----BEGIN CERTIFICATE-----` y `-----END CERTIFICATE-----`. Guarda `private.key` con permisos `0600` en una carpeta privada ignorada por git (`enablebanking/` en la raíz) o fuera del repositorio.
2. Activa la aplicación en modo restringido con _Activate by linking accounts_ vinculando tu cuenta Revolut ES.
3. Registra en _Allowed redirect URLs_ del panel de Enable Banking la URL exacta `https://127.0.0.1:8889/` y añade a `.env`: `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH=/ruta/absoluta/private.key` y `ENABLEBANKING_REDIRECT_URL=https://127.0.0.1:8889/`, idéntica a la registrada. El puerto 8888 queda para JupyterLab. `ENABLEBANKING_CALLBACK_TIMEOUT_SECONDS` (300 por defecto, entre 30 y 900) fija el tiempo que el retorno local espera la autorización.
4. Desde `bank_explorer.ipynb` o la pestaña Banca, pulsa «Iniciar autorización»: la aplicación levanta un listener HTTPS de un solo uso en `https://127.0.0.1:8889/`, solo en loopback, y muestra la URL SCA. La primera vez el navegador avisa del certificado autofirmado: acepta la excepción para `127.0.0.1`. Ese certificado y su clave se generan con `openssl` en `enablebanking/localhost.crt` y `enablebanking/localhost.key` (la clave queda con permisos `0600`); es distinto del certificado de la aplicación del panel. Tras autorizar, el `code` se captura automáticamente y la sincronización se completa sin copiarlo a mano. Si el retorno no llega en el plazo o el puerto está ocupado, queda «Código SCA» como respaldo manual, con «Completar y sincronizar»: pega ahí el `code` de la barra de direcciones tras el SCA. La aplicación no registra el `code` ni el `state` en logs y no los guarda.

Límites PSD2 verificados: consentimiento hasta 180 días, 4 lecturas en segundo plano por cuenta y endpoint cada 24 h y, pasada la ventana inicial de consentimiento, Revolut limita el historial a 90 días. Para años anteriores, sincroniza justo tras renovar el consentimiento o conserva los extractos exportados como respaldo.

### Extractos CSV/XLSX y cobertura de 90 días

El cuaderno `bank_explorer.ipynb` y la pestaña Banca del tablero permiten importar extractos de Revolut en CSV o XLSX con las cabeceras del extracto de muestra (`Type`, `Product`, `Started Date`, `Completed Date`, `Description`, `Amount`, `Fee`, `Currency`, `State`, `Balance`), sin credenciales bancarias. El saldo EUR del tablero procede de la fila más reciente en orden cronológico, ya venga de AIS o de un extracto.

La cobertura de 90 días se mide desde la última sincronización bancaria correcta (AIS o importación de extracto CSV/XLSX), no desde la fecha del último movimiento. Si no hay ninguna sincronización correcta o la última tiene más de 90 días, la aplicación pide un extracto actualizado y bloquea la autorización y la sincronización AIS (`BANCA_HUECO_90_DIAS`) mientras el hueco persista; dentro de la ventana, AIS está permitido aunque el último movimiento sea antiguo. La importación de CSV/XLSX permanece siempre disponible para cerrarlo; una fila en moneda distinta de EUR rechaza el extracto (`EXTRACTO_MONEDA_NO_SOPORTADA`) en lugar de descartarla en silencio. En el explorador bancario se pueden filtrar movimientos, consultar el detalle y adjuntar justificantes a cada movimiento. Encima de la lista, un resumen agregado en EUR muestra entradas, salidas, saldo neto y número de movimientos de los movimientos filtrados, con desgloses por contraparte y por mes; se calcula en la aplicación con `Decimal` y no se guarda.

## Comprobaciones

```bash
uv run ruff check .            # linter
uv run ruff format --check .   # formateador
uv run lint-imports            # 2 contratos de fronteras, 0 incumplimientos
uv run pytest                  # 560 tests
uv run alembic upgrade head    # 6 migraciones sobre base limpia
uv run alembic check           # esquema igual a los modelos
```

## Documentación

- [docs/CONSTITUTION.md](docs/CONSTITUTION.md) — objetivo, alcance, principios y datos personales.
- [AGENTS.md](AGENTS.md) — mapa de documentos y comandos para quien trabaja en el repositorio.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — capas, invariantes, flujos y verificación de fronteras.
- [docs/ERD.md](docs/ERD.md) — diagrama entidad-relación, 21 tablas, 6 migraciones y finalidad de datos personales.
- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — fases 1 a 6, criterios de aceptación y tests.
- [docs/SECURITY.md](docs/SECURITY.md) — seguridad, privacidad y criterio RGPD/LOPDGDD orientativo.
- [docs/tree.md](docs/tree.md) — estructura del proyecto.
- [docs/status.md](docs/status.md) — estado de las fases, decisiones cerradas y procedimiento para migrar una base anterior a las migraciones.

La aplicación **no genera ni presenta declaraciones fiscales** ni modelos 172, 173 o 721. Prepara información trazable para revisión de un profesional cualificado.
