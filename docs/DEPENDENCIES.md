# Dependencias

Todas las dependencias son de código abierto y se instalan localmente con `uv` o `pip`. Ninguna exige cuenta, API key ni pago. Las versiones mínimas igualan las declaradas en `pyproject.toml`; `import-linter` figura en el extra `dev`.

| Dependencia | Versión mínima | Licencia | Propósito | Cuenta | API key | Pago | ¿Deja de funcionar sin suscripción? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Python | 3.12 | PSF | Intérprete y biblioteca estándar (`decimal`, `sqlite3`, `hashlib`, `uuid`, `zipfile`, `zoneinfo`) | No | No | No | No |
| SQLAlchemy | 2.0.30 | MIT | ORM y conexión a SQLite con `Decimal` y FKs | No | No | No | No |
| Alembic | 1.13.0 | MIT | Migraciones versionadas del esquema SQLite | No | No | No | No |
| Pandas | 2.2.0 | BSD-3-Clause | Prevista para lectura y análisis de CSV/XLSX en fases posteriores | No | No | No | No |
| Web3.py | 7.0.0 | MIT | Prevista para consultas JSON-RPC de solo lectura en Fase 2 | No | No | No | No |
| Pydantic | 2.7.0 | MIT | Validación de esquemas de operaciones y efectivo | No | No | No | No |
| pydantic-settings | 2.3.0 | MIT | Carga tipada de ajustes locales desde `.env` y entorno | No | No | No | No |
| python-dotenv | 1.0.0 | MIT | Soporte de fichero `.env` local para token de Jupyter y RPC configurables | No | No | No | No |
| JupyterLab | 4.2.0 | BSD-3-Clause | Interfaz principal en `127.0.0.1` con token o contraseña | No | No | No | No |
| ipywidgets | 8.1.0 | BSD-3-Clause | Pestañas, formularios y tablas del tablero en cuadernos | No | No | No | No |
| ipykernel | 6.29.0 | BSD-3-Clause | Núcleo Python para ejecutar los cuadernos en JupyterLab | No | No | No | No |
| requests | 2.32.0 | Apache-2.0 | Cliente HTTP previsto para consultas a Frankfurter en Fase 5 | No | No | No | No |
| tzdata | 2024.1 | Python-2.0 | Zonas horarias en sistemas Windows | No | No | No | No |
| Pytest | 8.2.0 | MIT | Suite de 70 tests del proyecto | No | No | No | No |
| openpyxl | 3.1.0 | MIT | Exportación de informes a XLSX | No | No | No | No |
| import-linter | 2.0 | MIT | Verificación automática de 2 contratos de fronteras (`uv run lint-imports`) | No | No | No | No |
| uv (herramienta de instalación) | — | Apache-2.0 OR MIT | Gestor de entornos y dependencias; alternativa: `pip` + `venv` | No | No | No | No |

## Biblioteca estándar utilizada

`decimal.Decimal` para todo importe y cantidad, `sqlite3` para comprobaciones de integridad y respaldo, `hashlib` para hashes de filas y ficheros, `pathlib` para contención de rutas y `uuid` para nombres de ficheros privados. Las consultas HTTP opcionales a Frankfurter usan `requests`, también bajo licencia open source y sin clave.

## Integraciones externas de solo lectura

| Integración | Endpoint o formato | Cuenta | API key | Pago | Detalle |
| --- | --- | --- | --- | --- | --- |
| Revolut España | Exportación manual CSV/XLSX desde la app web | No para importar | No | No | Sin credenciales bancarias ni Open Banking; ver `docs/ZERO-COST-AUDIT.md`. |
| Base Mainnet | `https://mainnet.base.org` (HTTP, chain 8453) | No | No | No | RPC público gratuito, con límites y sin SLA; configurable a otro RPC público o nodo local. |
| Polygon PoS | `https://polygon.drpc.org` (HTTP, chain 137) | No | No | No | RPC público listado en la documentación oficial; configurable a otro proveedor público o nodo local. |
| Frankfurter (BCE) | `https://api.frankfurter.dev/v2/rate/usd/eur?providers=ecb` | No | No | No | Opcional y autohospedable; la app funciona sin red con tipos manuales o cacheados. |

## Criterio de incorporación de dependencias

Toda dependencia nueva debe ser open source, no exigir cuenta ni pago para el uso personal y quedar registrada en `docs/ZERO-COST-AUDIT.md` antes de añadirse a `pyproject.toml`. Quedan excluidos los servicios de pago, las bases de datos hosted, el almacenamiento cloud y los SDK de IA externa.
