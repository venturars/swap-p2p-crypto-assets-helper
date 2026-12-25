# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar activos fiat en euros y criptoactivos personales.

La interfaz principal es JupyterLab con ipywidgets, sobre Python 3.12+, SQLAlchemy 2.x, SQLite, Alembic, Pandas, Web3.py, Pydantic, python-dotenv, Pytest, openpyxl e import-linter. Pandas y Web3.py están declarados para fases posteriores..

## Requisitos

- Python 3.12 o superior.
- `uv` (recomendado) o `pip` con `venv`.

## Arranque local

```bash
# Con uv
uv sync
uv run alembic upgrade head
uv run python -m crypto_manager.ui.launcher

# Con pip y venv
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
jupyter lab --ip=127.0.0.1 --port=8888 --ServerApp.token="<token-local>"
```

El lanzador abre JupyterLab solo en `127.0.0.1`, lee `JUPYTER_TOKEN` de `.env` (si no existe, genera uno aleatorio y lo guarda en `.env` con `0600`, sin imprimirlo) y abre el navegador. También puede ejecutarse el cuaderno `src/crypto_manager/ui/launch.ipynb` desde un kernel local. El tablero de trabajo es `src/crypto_manager/ui/dashboard.ipynb`. La base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`, con permisos `0700` en directorios y `0600` en ficheros. `SYNC_ON_STARTUP` está reservado para futuras sincronizaciones y hoy no activa ninguna tarea.

Comprobaciones de Fase 1 (verificadas):

```bash
uv run ruff check .            # linter
uv run ruff format --check .   # formateador
uv run pytest                  # 96 tests
uv run lint-imports  # 2 contratos de fronteras, 0 incumplimientos
uv run alembic upgrade head  # migraciones 238fe829d9b3, b7c4e91a2d05, c2f8a10b4e71 y d4e7b91c3a20 sobre base limpia
```

## Documentación

- [docs/CONSTITUTION.md](docs/CONSTITUTION.md) — objetivo, alcance, principios y datos personales.
- [AGENTS.md](AGENTS.md) — mapa de documentos y comandos para quien trabaja en el repositorio.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — capas, invariantes, flujos y verificación de fronteras.
- [docs/ERD.md](docs/ERD.md) — diagrama entidad-relación, 17 tablas, 4 migraciones y política de auditoría.
- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — fases 1 a 6, criterios de aceptación y tests.
- [docs/SECURITY.md](docs/SECURITY.md) — seguridad, privacidad y criterio RGPD/LOPDGDD orientativo.
- [docs/tree.md](docs/tree.md) — estructura del proyecto.
- [docs/status.md](docs/status.md) — estado de las fases.

La aplicación no presenta declaraciones fiscales ni modelos informativos. Prepara información para revisión de un profesional cualificado.
