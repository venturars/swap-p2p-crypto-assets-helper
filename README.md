# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar EUR/USDC personales.

La interfaz principal es JupyterLab con ipywidgets, sobre Python 3.12+, SQLAlchemy 2.x, SQLite, Alembic, Pandas, Web3.py, Pydantic, python-dotenv, Pytest, openpyxl e import-linter. Pandas y Web3.py están declarados para fases posteriores. Ver [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) y [docs/ZERO-COST-AUDIT.md](docs/ZERO-COST-AUDIT.md).

## Requisitos

- Python 3.12 o superior.
- `uv` (recomendado) o `pip` con `venv`.

## Arranque local

```bash
# Con uv
uv sync
uv run alembic upgrade head
uv run jupyter lab --ip=127.0.0.1 --port=8888 --ServerApp.token="<token-local>"

# Con pip y venv
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
jupyter lab --ip=127.0.0.1 --port=8888 --ServerApp.token="<token-local>"
```

Abrir la URL que muestra JupyterLab e introducir el token local, y abrir `notebooks/dashboard.ipynb`. La base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`, con permisos `0700` en directorios y `0600` en ficheros. `SYNC_ON_STARTUP` está reservado para futuras sincronizaciones y hoy no activa ninguna tarea.

Comprobaciones de Fase 1 (verificadas):

```bash
uv run pytest        # 70 tests
uv run lint-imports  # 2 contratos de fronteras, 0 incumplimientos
uv run alembic upgrade head  # migración 238fe829d9b3 sobre base limpia
```

## Estructura

La estructura del proyecto está en [docs/tree.md](docs/tree.md).

## Estado de las fases

| Fase                               | Estado                        | Contenido                                                                                                                                                                                                                                                                                   |
| ---------------------------------- | ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 · Fundación y notebook funcional | **Implementada y verificada** | Configuración `.env`, 17 tablas ORM con `Decimal`/UTC, migración `238fe829d9b3`, servicios de operaciones, efectivo, documentos, exportación CSV/XLSX, respaldo/restauración, tablero de 8 pestañas en `notebooks/dashboard.ipynb`, 70 tests y `uv run lint-imports` (2 contratos en verde) |
| 2 · Blockchain                     | Pendiente                     | Registro de carteras, USDC nativo de Base y Polygon PoS en solo lectura, sincronización histórica e incremental                                                                                                                                                                             |
| 3 · Banca                          | Pendiente                     | Importación CSV/XLSX de Revolut, clasificación, detección de duplicados e incrementales                                                                                                                                                                                                     |
| 4 · Conciliación                   | Pendiente                     | Motor de sugerencias, confirmación manual y comprobaciones contables                                                                                                                                                                                                                        |
| 5 · Fiscalidad e informes          | Pendiente                     | FIFO, lotes, eventos IRPF, tipos EUR/USD y exportación para revisión profesional                                                                                                                                                                                                            |
| 6 · Hardening                      | Parcial (base en Fase 1)      | Logging con redacción de credenciales, `.gitignore`, permisos restrictivos, confirmación de borrado y respaldo verificado; restan bloqueo RGPD, `PRAGMA integrity_check`, mapeo de códigos de error, cifrado de copias y revisión final                                                     |

Antes de implementar las fases 2 a 5 deben resolverse los huecos y consultas legales de [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md).

## Documentación

- [docs/CONSTITUTION.md](docs/CONSTITUTION.md) — objetivo, alcance, principios y datos personales.
- [AGENTS.md](AGENTS.md) — mapa de documentos y comandos para quien trabaja en el repositorio.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — capas, invariantes, flujos y verificación de fronteras.
- [docs/ERD.md](docs/ERD.md) — diagrama entidad-relación, 17 tablas y política de auditoría.
- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — fases 1 a 6, criterios de aceptación y tests.
- [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) — dependencias, licencias y versiones mínimas.
- [docs/SECURITY.md](docs/SECURITY.md) — seguridad, privacidad y criterio RGPD/LOPDGDD orientativo.
- [docs/ZERO-COST-AUDIT.md](docs/ZERO-COST-AUDIT.md) — auditoría €0/mes y límites verificados de las integraciones.
- [docs/ASSUMPTIONS.md](docs/ASSUMPTIONS.md) — supuestos, huecos, consultas legales y fuentes oficiales.
- [docs/ISSUE-01-SPEC.md](docs/ISSUE-01-SPEC.md) — spec, plan y tasks de la primera tarea.
- [docs/tree.md](docs/tree.md) — estructura del proyecto.

La aplicación no presenta declaraciones fiscales ni modelos informativos. Prepara información para revisión de un profesional cualificado.
