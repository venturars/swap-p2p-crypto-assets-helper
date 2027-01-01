# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar activos fiat en euros y criptoactivos personales, justificantes y fiscalidad orientativa del IRPF español. **Coste recurrente: €0/mes.** Sin credenciales bancarias, sin claves privadas de carteras, sin envío de transacciones, sin servicios de pago y sin envío de datos a IA externa.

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

El lanzador sirve `src/crypto_manager/ui/` como raíz de JupyterLab y abre esa raíz en el navegador **solo en `127.0.0.1`**; la persona elige el cuaderno desde ahí. Lee `JUPYTER_TOKEN` de `.env` (si no existe, genera un token aleatorio y lo guarda en `.env` con permisos `0600`, sin imprimirlo) y abre el navegador.

Los cuadernos de `src/crypto_manager/ui/` son la interfaz interactiva. La base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`.

El cuaderno `transfers_hub.ipynb` es el centro de transferencias con las secciones en este orden: Calculadora, Refrescos, Emparejamiento, Alta manual de un movimiento en efectivo, Envío por transferencia bancaria y Envío desde wallet. La calculadora es orientativa: su tipo de cambio sale siempre de la API y muestra su fuente (Frankfurter/BCE o CoinGecko) sin persistirla; sus cifras no son vinculantes y no se guardan, un único aviso orientativo lo recuerda y cambiar de pata o de candidato limpia los resultados cálidos de la pantalla. Emparejamiento enlaza 1:1 los movimientos reales y el alta manual registra movimientos de efectivo. Las dos secciones de envío explican cómo se hace un envío por transferencia bancaria y uno desde la wallet, cada una con su listado de solo lectura de los movimientos ya registrados, con filtro y paginación; el cuaderno no ejecuta transferencias. Solo las dos secciones de envío terminan con un botón «Refrescar listado» al pie, que recarga su listado desde la base local reaplicando el filtro guardado y volviendo a la primera página, sin sincronizar nada; la pantalla carga patas y candidatos al abrirse y los recarga por programa tras el alta de efectivo, la creación del enlace y los refrescos, y la sincronización del banco y de las wallets es cosa exclusiva de los tres botones de «Refrescos».

## Configuración en `.env`

| Variable                                                                               | Uso                                                                                                                                                                                |
| -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DATABASE_URL`, `DOCUMENTS_DIR`, `BACKUP_DIR`                                          | Rutas locales de la BD, documentos y copias.                                                                                                                                       |
| `JUPYTER_TOKEN`, `jupyter_port` (`JUPYTER_PORT`)                                       | Token y puerto del servidor local; el token nunca se muestra en celdas ni logs.                                                                                                    |
| `DEFAULT_COMMISSION_PCT`                                                               | Comisión global por defecto (`0.025` = 2,5 %), sustituible por operación.                                                                                                          |
| `FX_API_BASE_URL`, `FX_RATE_SOURCE`, `FX_RATE_PROVIDER`, `USD_STABLECOIN_SYMBOLS`      | Fuente del tipo EUR/USD para valorar saldos en EUR (`frankfurter` con caché en `exchange_rates`, o `manual` leyendo solo esa tabla) y símbolos de stablecoins USD con paridad 1:1. |
| `COINGECKO_API_BASE_URL`, `COINGECKO_IDS`                                              | Precios cripto para la calculadora del centro de transferencias: URL de la API pública de CoinGecko (sin clave) y mapeo `SÍMBOLO:id` separado por comas.                             |
| `RPC_MAX_BLOCK_RANGE`                                                                  | Lotes máximos de `eth_getLogs`; el cliente reduce el rango si el proveedor anuncia un tope menor.                                                                                  |
| `ENABLEBANKING_APP_ID`, `ENABLEBANKING_PRIVATE_KEY_PATH`, `ENABLEBANKING_REDIRECT_URL` | Lectura AIS autónoma de Revolut (opcional; ver `bank_explorer.ipynb`). La clave RSA queda fuera del repositorio.                                                                   |
| `TAX_REPURCHASE_RULE`                                                                  | `allow_loss` (por defecto) o `defer_loss`; política fiscal de recompra con pérdidas.                                                                                               |

## Comprobaciones

```bash
uv run ruff check .            # linter
uv run ruff format --check .   # formateador
uv run lint-imports            # verificación de fronteras
uv run pytest                  # tests
uv run alembic upgrade head    # aplicar migraciones
uv run alembic check           # esquema igual a los modelos
```

## Documentación

- [docs/CONSTITUTION.md](docs/CONSTITUTION.md) — objetivo, alcance, principios y datos personales.
- [AGENTS.md](AGENTS.md) — mapa de documentos y comandos para quien trabaja en el repositorio.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — capas, invariantes, flujos y verificación de fronteras.
- [docs/ERD.md](docs/ERD.md) — diagrama entidad-relación y finalidad de datos personales.
- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — fases 1 a 6, criterios de aceptación y tests.
- [docs/SECURITY.md](docs/SECURITY.md) — seguridad, privacidad y criterio RGPD/LOPDGDD orientativo.
- [docs/tree.md](docs/tree.md) — estructura del proyecto.
- [docs/status.md](docs/status.md) — estado de las fases, decisiones cerradas y procedimiento para migrar una base anterior a las migraciones.

La aplicación **no genera ni presenta declaraciones fiscales** ni modelos 172, 173 o 721. Prepara información trazable para revisión de un profesional cualificado.
