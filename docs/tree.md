# Estructura del proyecto

```text
alembic.ini                        Configuración de Alembic (script_location = src/crypto_manager/migrations)
src/crypto_manager/migrations/     Migraciones 238fe829d9b3 (inicial), b7c4e91a2d05 (multi-activo) c2f8a10b4e71 (emisión nativa genérica) y d4e7b91c3a20 (comisión por operación)
src/crypto_manager/ui/             Capa de presentación: dashboard.py, dashboard.ipynb, wallet_explorer.py, wallet_explorer.ipynb y launcher.py
src/crypto_manager/operations/     Servicios de operaciones/efectivo, esquemas y DomainError
src/crypto_manager/documents/      Carga, validación y baja confirmada de justificantes
src/crypto_manager/backup/         Copia ZIP y restauración verificada por manifiesto
src/crypto_manager/reports/        Exportación CSV/XLSX con Decimal como texto
src/crypto_manager/repositories/   Escritura de audit_log y utilidades de acceso
src/crypto_manager/database/       Motor SQLite, PRAGMA foreign_keys=ON y session_scope
src/crypto_manager/models/         17 entidades ORM, Base.created_at y UTCDateTime
src/crypto_manager/banking/        BankProvider, EnableBankingProvider (AIS) y contrato CSV/XLSX
src/crypto_manager/blockchain/     Redes, contratos verificados, RPC, decodificación de Transfer (transfers.py), sincronización por lotes por red y por cartera (sync.py) y registro de carteras
src/crypto_manager/reconciliation/ Motor de conciliación (Fase 4, pendiente)
src/crypto_manager/taxation/       Lotes y eventos fiscales (Fase 5, pendiente)
src/crypto_manager/config/         Settings, constantes y RedactingFilter
tests/                             271 tests en ficheros planos test_*.py, incluido test_wallet_sync.py (sincronización por cartera)
docs/                              Arquitectura, ERD, plan, seguridad, estado y estructura
```
