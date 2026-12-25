# swap-p2p-crypto-assets-helper

Aplicación local-first para gestionar EUR/USDC personales: Revolut España, efectivo, USDC nativo en Base y Polygon PoS, justificantes y fiscalidad orientativa del IRPF español. Coste recurrente objetivo: **€0/mes**. Sin credenciales bancarias, sin claves privadas, sin servicios de pago y sin envío de datos a IA externa.

La interfaz principal es JupyterLab con ipywidgets, sobre Python 3.12+, SQLAlchemy 2.x, SQLite, Alembic, Pandas, Web3.py, Pydantic, python-dotenv, Pytest y openpyxl. Ver [docs/DEPENDENCIES.md](docs/DEPENDENCIES.md) y [docs/ZERO-COST-AUDIT.md](docs/ZERO-COST-AUDIT.md).

## Requisitos

- Python 3.12 o superior.
- `uv` (recomendado) o `pip` con `venv`.
- Ninguna cuenta, API key ni suscripción externa.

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

Abrir la URL que muestra JupyterLab e introducir el token local. No usar `--no-token`, `--ip=0.0.0.0` ni `--allow-root`. El token se guarda en `.env` sin versionar; la base SQLite vive en `data/app.db`, los justificantes en `private_documents/` y los respaldos en `backups/`, fuera del control de versiones y con permisos restrictivos.

Comprobaciones:

```bash
uv run pytest        # o pytest dentro del venv
uv run lint-imports  # verificación de fronteras de capas
```

## Estructura prevista

```text
notebooks/                         Cuadernos JupyterLab y raíz de composición
src/crypto_manager/ui/             Tablero ipywidgets, validación de forma
src/crypto_manager/operations/     Servicios y esquemas de operaciones y efectivo
src/crypto_manager/reconciliation/ Conciliación de movimientos y pagos
src/crypto_manager/taxation/       Lotes FIFO y eventos del IRPF
src/crypto_manager/documents/      Archivado privado de justificantes
src/crypto_manager/backup/         Copia local y restauración
src/crypto_manager/reports/        Exportación XLSX/CSV para revisión
src/crypto_manager/repositories/   Acceso a datos y auditoría
src/crypto_manager/database/       Sesión SQLite
src/crypto_manager/models/         17 entidades ORM y tipos Decimal
src/crypto_manager/banking/        Importación de extractos Revolut
src/crypto_manager/blockchain/     RPC de solo lectura para Base y Polygon
src/crypto_manager/config/         Ajustes locales y logging sin secretos
migrations/                        Migraciones Alembic
tests/                             Pruebas por capa y extremo a extremo
docs/                              Arquitectura, ERD, plan, dependencias, seguridad, coste y supuestos
```

## Estado de las fases

| Fase | Estado | Contenido |
| --- | --- | --- |
| 1 · Fundación y notebook funcional | Documentada; base en el árbol, verificación pendiente | Esquema SQLite de 17 tablas, Alembic, fronteras de capas y `notebooks/dashboard.ipynb` |
| 2 · Importación bancaria, efectivo y documentos | Pendiente | CSV/XLSX de Revolut, efectivo y justificantes privados |
| 3 · Sincronización on-chain | Pendiente | USDC nativo de Base y Polygon PoS en solo lectura |
| 4 · Valoración y conciliación | Pendiente | Tipos EUR, Frankfurter/BCE con modo manual, pagos |
| 5 · Lotes fiscales e informe | Pendiente | FIFO, eventos IRPF y exportación para revisión profesional |
| 6 · Seguridad, respaldo y cierre | Pendiente | Confirmación de borrado, copia local y auditoría de coste |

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

La aplicación no presenta declaraciones fiscales ni modelos informativos. Prepara información para revisión de un profesional cualificado.
