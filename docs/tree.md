# Estructura del proyecto

```text
alembic.ini                        Configuración de Alembic (script_location = migrations)
migrations/                        Migraciones 238fe829d9b3 (inicial), b7c4e91a2d05 (multi-activo) y c2f8a10b4e71 (emisión nativa genérica) y d4e7b91c3a20 (comisión por operación)
notebooks/                         Cuadernos JupyterLab; dashboard.ipynb es el punto de entrada
src/crypto_manager/ui/             Tablero ipywidgets (build_dashboard) y raíz de composición
src/crypto_manager/operations/     Servicios de operaciones/efectivo, esquemas y DomainError
src/crypto_manager/documents/      Carga, validación y baja confirmada de justificantes
src/crypto_manager/backup/         Copia ZIP y restauración verificada por manifiesto
src/crypto_manager/reports/        Exportación CSV/XLSX con Decimal como texto
src/crypto_manager/repositories/   Escritura de audit_log y utilidades de acceso
src/crypto_manager/database/       Motor SQLite, PRAGMA foreign_keys=ON y session_scope
src/crypto_manager/models/         17 entidades ORM, Base.created_at y UTCDateTime
src/crypto_manager/banking/        Interfaz BankProvider y proveedor sin credenciales (Fase 3)
src/crypto_manager/blockchain/     Constantes y cliente RPC de solo lectura (Fase 2)
src/crypto_manager/reconciliation/ Motor de conciliación (Fase 4, pendiente)
src/crypto_manager/taxation/       Lotes y eventos fiscales (Fase 5, pendiente)
src/crypto_manager/config/         Settings, constantes y RedactingFilter
tests/                             85 tests en ficheros planos test_*.py
docs/                              Arquitectura, ERD, plan, seguridad, estado, estructura y huecos
```
