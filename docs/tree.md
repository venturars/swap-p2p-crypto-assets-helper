# Estructura del proyecto

```text
alembic.ini                        Configuración de Alembic (script_location = src/crypto_manager/migrations)
src/crypto_manager/migrations/     Migraciones 238fe829d9b3 (inicial), b7c4e91a2d05 (multi-activo), c2f8a10b4e71 (emisión nativa genérica), d4e7b91c3a20 (comisión por operación), f3a8c1d5e902 (carteras unificadas), a9d3e6f1c825 (catálogo de redes y tokens) y e7c4b2a9d310 (adjuntos de documentos a movimientos bancarios) y b1d9f4e6a720 (retira las columnas de origen de bank_transactions) y c5a2e8d1f473 (retira recibo y notas de cash_movements y limpia sus claves en audit_log)
src/crypto_manager/ui/             Capa de presentación: dashboard.py, dashboard.ipynb, clipboard.py (copia al portapapeles del sistema), theme.py, bank_explorer.py, bank_explorer.ipynb, cash_explorer.py, cash_explorer.ipynb, wallet_explorer.py, wallet_explorer.ipynb, wallet_registry.py, wallet_registry.ipynb, catalog.py, catalog.ipynb y launcher.py y errors.py (criterio común de mensajes de error saneados)
src/crypto_manager/operations/     Servicios de operaciones/efectivo, registro de carteras (wallets.py, WalletRegistryService), catálogo de redes y tokens (catalog.py, CatalogService), estado de la última sincronización bancaria (banking_sync_status.py), esquemas y DomainError
src/crypto_manager/documents/      Carga, validación, asociación a movimientos bancarios y baja confirmada de justificantes
src/crypto_manager/backup/         Copia ZIP y restauración verificada por manifiesto
src/crypto_manager/reports/        Exportación CSV/XLSX con Decimal como texto
src/crypto_manager/repositories/   Escritura de audit_log, consultas del catálogo (catalog.py) y utilidades de acceso
src/crypto_manager/database/       Motor SQLite, PRAGMA foreign_keys=ON y session_scope
src/crypto_manager/models/         21 entidades ORM (incluye wallet_networks, wallet_tokens, catalog_networks y catalog_tokens), Base.created_at y UTCDateTime
src/crypto_manager/banking/        BankProvider, EnableBankingProvider (AIS de solo lectura), listener local del retorno AIS (local_callback.py)
src/crypto_manager/blockchain/     Validación de contratos y configuración de red desde el catálogo (networks.py), RPC y prueba de solo lectura, decodificación de Transfer (transfers.py), sincronización por lotes por red y por cartera (sync.py) y registro de carteras
src/crypto_manager/reconciliation/ Motor de conciliación (Fase 4, pendiente)
src/crypto_manager/taxation/       Lotes y eventos fiscales (Fase 5, pendiente)
src/crypto_manager/config/         Settings, constantes y RedactingFilter
tests/                             641 tests en ficheros planos test_*.py, incluidos test_cash_service.py (servicio de efectivo: lista, detalle con fecha de alta, resumen y filtros) y test_cash_explorer.py (presentación y cuaderno de efectivo), test_cash_movement_migration.py (migración c5a2e8d1f473 sobre base temporal), test_bank_origin_cleanup.py (retirada del origen de los movimientos y de los adjuntos del explorador), test_bank_local_callback.py (retorno local AIS), test_bank_sync_now.py (sincronización con la sesión AIS existente), test_bank_summary.py (resumen de totales del explorador bancario), test_network_catalog.py (catálogo de redes y tokens; siembra en catalog_seed.py), test_wallet_sync.py (sincronización por cartera), test_schema_guard.py (blindaje de ensure_schema), test_wallet_registry.py, test_wallet_registry_ui.py (presentación del registro y copia de dirección), test_wallet_migration.py, test_wallet_sync_tokens.py, test_theme.py (estilo del tema y del botón de baja), test_ui.py, test_coverage_ui.py, test_wallet_report.py, test_wallet_explorer_ui.py (presentación del explorador, copia, detalle y cuaderno), test_bank_movimientos.py (movimientos bancarios, ficha, explorador y tablero), test_bank_sync_status.py (última sincronización AIS informativa), test_launcher.py, test_blockchain_sync.py y test_blockchain_transfers.py
docs/                              Arquitectura, ERD, plan, seguridad, estado y estructura
```
