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

El cuaderno `accounts_hub` (`src/crypto_manager/ui/accounts_hub.ipynb`) muestra los saldos de banco, efectivo y de cada cartera activa con su total en EUR, sin desglose por red ni por token; la cartera aparece con su alias o su dirección abreviada y se marca como incompleta, con el número de tokens pendientes, si alguno no tiene valor EUR; da de alta, corrige y da de baja los enlaces entre movimientos (la baja pide un segundo clic sobre el mismo botón «Dar de baja»; al armarla aparece «Cancelar» junto al botón, que la desarma sin dar de baja), que unen una operación de entrada y una de salida con una nota de texto local, sin tipo, contraparte ni comisión; y presenta el resultado de esos enlaces con un selector de periodicidad (Día, Semana ISO, Mes y Año; por defecto, Mes): recibido EUR, enviado EUR, beneficio EUR y en porcentaje, y número de transacciones, con una fila de total. Cada movimiento se valora en EUR con el importe completo del movimiento: el EUR vale por sí mismo, y una stablecoin USD usa el tipo EUR/USD del día; otra cripto no se ofrece como candidata por ahora. El tipo EUR/USD se redondea a cuatro decimales antes de valorar, y el valor EUR de cada movimiento a céntimos. El tipo EUR/USD se pide siempre a la fuente configurada para la fecha del movimiento; si esa fecha cae en fin de semana o festivo, es el del último día con tipo publicado, y esa fecha efectiva es la que se guarda con el tipo y se cachea en `exchange_rates`. Si la fuente no responde o no tiene tipo, se usa el tipo manual guardado con fecha igual o anterior. Sin tipo EUR/USD para la fecha, el enlace no se guarda y el tipo se fija en el apartado «Conciliación de tipos» del cuaderno `wallet_explorer`, que lista los movimientos on-chain sin tipo y guarda el tipo manual de esa fecha con cuatro decimales. El beneficio de cada enlace es la entrada menos la salida en EUR, y el listado muestra el tanto efectivo en porcentaje del movimiento de salida, con signo, y una columna de estado con `ok`, `dado de baja` o `cartera inactiva`, cuyo motivo aparece en el detalle. Se selecciona un enlace con el botón de su fila y el detalle se actualiza al momento. El detalle abre con un resumen del enlace (id, fecha, tanto efectivo, beneficio, estado con su motivo y nota) antes de la tabla de movimientos. La nota rechaza NIF, DNI, NIE e IBAN español (`NOTA_NO_VALIDA`); esa validación no sustituye la responsabilidad del titular de no escribir otros datos identificativos en la nota. La nota no entra en la auditoría ni en las exportaciones, y se conserva seis años desde la última fecha de los dos movimientos, con bloqueo y purga previstos para la Fase 6. La tabla de movimientos del detalle muestra por movimiento el sentido, el origen, el identificador, el importe y el activo, y después el valor EUR, el tipo aplicado y la fuente.

## Configuración en `.env`

| Variable                                                                               | Uso                                                                                                                                                                                |
| -------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `DATABASE_URL`, `DOCUMENTS_DIR`, `BACKUP_DIR`                                          | Rutas locales de la BD, documentos y copias.                                                                                                                                       |
| `JUPYTER_TOKEN`, `jupyter_port` (`JUPYTER_PORT`)                                       | Token y puerto del servidor local; el token nunca se muestra en celdas ni logs.                                                                                                    |
| `DEFAULT_COMMISSION_PCT`                                                               | Comisión global por defecto (`0.025` = 2,5 %), sustituible por operación.                                                                                                          |
| `FX_API_BASE_URL`, `FX_RATE_SOURCE`, `FX_RATE_PROVIDER`, `USD_STABLECOIN_SYMBOLS`      | Fuente del tipo EUR/USD para valorar saldos en EUR (`frankfurter` con caché en `exchange_rates`, o `manual` leyendo solo esa tabla) y símbolos de stablecoins USD con paridad 1:1. |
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

`uv run alembic check` compara el esquema con los modelos. Una base creada antes de los enlaces de transferencias necesita `uv run alembic upgrade head` antes de abrir el lanzador o los cuadernos; el procedimiento está en `docs/status.md`.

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
