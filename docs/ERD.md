# Modelo entidad-relación

El esquema tiene 24 tablas definidas en `src/crypto_manager/models/entities.py` y creadas por las migraciones `src/crypto_manager/migrations/versions/238fe829d9b3_initial_schema.py`, `src/crypto_manager/migrations/versions/b7c4e91a2d05_generic_asset_amounts.py`, `src/crypto_manager/migrations/versions/c2f8a10b4e71_rename_native_issuance.py`, `src/crypto_manager/migrations/versions/d4e7b91c3a20_operation_commission_pct.py`, `src/crypto_manager/migrations/versions/f3a8c1d5e902_unified_wallets.py` (carteras unificadas, tras `d4e7b91c3a20`) y `src/crypto_manager/migrations/versions/a9d3e6f1c825_network_token_catalog.py` (catálogo de redes y tokens, tras `f3a8c1d5e902`), y `src/crypto_manager/migrations/versions/e7c4b2a9d310_bank_transaction_documents.py` (`documents.bank_transaction_id`, tras `a9d3e6f1c825`) y `src/crypto_manager/migrations/versions/b1d9f4e6a720_bank_transactions_drop_origin.py` (retira de `bank_transactions` las columnas de origen, tras `e7c4b2a9d310`) y `src/crypto_manager/migrations/versions/c5a2e8d1f473_cash_movement_drop_receipt_notes.py` (retira de `cash_movements` `receipt_number` y `notes`, y limpia sus claves en `audit_log`, tras `b1d9f4e6a720`) y `src/crypto_manager/migrations/versions/e2b7d4a9c318_transfer_links.py` (crea `transfer_links` y `transfer_link_legs`, tras `c5a2e8d1f473`), y `src/crypto_manager/migrations/versions/a4c9e1f7b230_transfer_link_cleanup.py` (limpieza de enlaces: añade `transfer_links.notes` y retira las columnas sin uso de `transfer_links` y `transfer_link_legs`, tras `e2b7d4a9c318`) y `src/crypto_manager/migrations/versions/d8f3a6c2e917_transfer_link_valuation_required.py` (retira `valuation_status` y hace obligatoria la valoración de los movimientos de enlace, tras `a4c9e1f7b230`), y `src/crypto_manager/migrations/versions/f4c9b7a2e815_hardening_decimals_and_ais_fingerprint.py` (CHECK de decimales exactos, incluida la forma canónica de `tax_events.quantity`, cantidades fiscales `ExactDecimal`, retirada del índice redundante de `bank_accounts` y recálculo de la huella AIS estable y eliminación de duplicados, tras `d8f3a6c2e917`), y `src/crypto_manager/migrations/versions/a7e1c3d9b502_retention_blocks_and_audit_mask.py` (crea `retention_blocks` y enmascara claves RPC en `audit_log`, tras `f4c9b7a2e815`), que se aplican con `uv run alembic upgrade head`. SQLite activa `PRAGMA foreign_keys=ON` y `PRAGMA journal_mode=WAL` en cada conexión de la aplicación (`src/crypto_manager/database/session.py`); las conexiones de Alembic no los activan.

## Diagrama Mermaid

El diagrama refleja las 24 tablas tras las catorce migraciones con sus columnas clave; el catálogo completo de columnas, tipos, índices y restricciones está en las secciones siguientes y en `entities.py`. `transfer_links` y `transfer_link_legs` tienen escritura desde el servicio de enlaces (`operations/transfer_links.py`), que usa el cuaderno `ui/accounts_hub.ipynb`; un enlace guarda dos movimientos, uno de entrada y otro de salida, que apuntan cada uno a un único movimiento de origen bancario, de efectivo o on-chain. `wallets`, `wallet_networks`, `wallet_tokens`, `blockchain_transactions` y `sync_history` tienen escritura desde el registro de carteras (`wallet_registry`) y la sincronización on-chain (implementada). `catalog_networks` y `catalog_tokens` tienen escritura desde el servicio de catálogo (`operations/catalog.py`), que usa el cuaderno `ui/catalog.ipynb`. `bank_accounts`, `counterparties`, `bank_transactions`, `import_batches` y la parte bancaria de `sync_history` se escriben desde la sincronización AIS. `exchange_rates` se escribe desde la consulta a la fuente de tipos EUR/USD (con la fecha efectiva que devuelve) y desde la conciliación manual de `wallet_explorer` (fuente `manual`). Las tablas `tax_lots` y `tax_events` se poblarán cuando se implemente el cálculo fiscal.

```mermaid
erDiagram
    ASSETS ||--o{ TOKENS : "asset_id"
    ASSETS ||--o{ OPERATIONS : "asset_id"
    ASSETS ||--o{ BLOCKCHAIN_TRANSACTIONS : "asset_id"
    ASSETS ||--o{ TAX_LOTS : "asset_id"
    TOKENS ||--o{ BLOCKCHAIN_TRANSACTIONS : "token_id"
    WALLETS ||--o{ BLOCKCHAIN_TRANSACTIONS : "wallet_id"
    WALLETS ||--o{ WALLET_NETWORKS : "wallet_id"
    WALLETS ||--o{ WALLET_TOKENS : "wallet_id"
    TOKENS ||--o{ WALLET_TOKENS : "token_id"
    BANK_ACCOUNTS ||--o{ BANK_TRANSACTIONS : "account_id"
    IMPORT_BATCHES ||--o{ BANK_TRANSACTIONS : "import_batch_id"
    COUNTERPARTIES ||--o{ OPERATIONS : "counterparty_id"
    OPERATIONS ||--o{ PAYMENTS : "operation_id"
    OPERATIONS ||--o{ BANK_TRANSACTIONS : "operation_id"
    OPERATIONS ||--o{ CASH_MOVEMENTS : "operation_id"
    OPERATIONS ||--o{ BLOCKCHAIN_TRANSACTIONS : "operation_id"
    OPERATIONS ||--o{ DOCUMENTS : "operation_id"
    BANK_TRANSACTIONS ||--o{ DOCUMENTS : "bank_transaction_id"
    OPERATIONS ||--o{ TAX_LOTS : "source_operation_id"
    OPERATIONS ||--o{ TAX_EVENTS : "operation_id"
    BANK_TRANSACTIONS ||--o{ PAYMENTS : "bank_transaction_id"
    CASH_MOVEMENTS ||--o{ PAYMENTS : "cash_movement_id"
    DOCUMENTS ||--o{ CASH_MOVEMENTS : "document_id"
    BLOCKCHAIN_TRANSACTIONS ||--o{ TAX_LOTS : "source_blockchain_tx_id"
    BLOCKCHAIN_TRANSACTIONS ||--o{ TAX_EVENTS : "disposal_blockchain_tx_id"
    TAX_LOTS ||--o{ TAX_EVENTS : "acquisition_lot_id"
    CATALOG_NETWORKS ||--o{ CATALOG_TOKENS : "chain_id"
    TRANSFER_LINKS ||--o{ TRANSFER_LINK_LEGS : "link_id"
    BANK_TRANSACTIONS ||--o{ TRANSFER_LINK_LEGS : "bank_transaction_id"
    CASH_MOVEMENTS ||--o{ TRANSFER_LINK_LEGS : "cash_movement_id"
    BLOCKCHAIN_TRANSACTIONS ||--o{ TRANSFER_LINK_LEGS : "blockchain_transaction_id"

    ASSETS {
        int id PK
        string code UK
        string name
        string asset_type
        int decimals
        string economic_group
        string notes
        string created_at
    }
    TOKENS {
        int id PK
        int chain_id
        string contract_address
        string original_address
        string symbol
        int decimals
        int asset_id FK
        bool is_native_issuance
        string created_at
    }
    BANK_ACCOUNTS {
        int id PK
        string provider
        string external_account_id
        string name
        string iban_last4
        string currency
        bool is_active
        string created_at
    }
    COUNTERPARTIES {
        int id PK
        string name UK
        string reference
        string kind
        string created_at
    }
    OPERATIONS {
        string id PK
        string operation_type
        string status
        string occurred_at
        numeric eur_amount
        string crypto_amount
        int asset_id FK
        numeric exchange_rate
        numeric fee_eur
        string fee_crypto
        numeric commission_pct
        int counterparty_id FK
        string tax_classification
        string updated_at
        string created_at
    }
    PAYMENTS {
        int id PK
        string operation_id FK
        int bank_transaction_id FK
        int cash_movement_id FK
        string direction
        numeric amount_eur
        string currency
        date value_date
        string updated_at
        string created_at
    }
    BANK_TRANSACTIONS {
        int id PK
        int account_id FK
        int import_batch_id FK
        date booking_date
        numeric amount_eur
        string fingerprint
        json raw_payload
        string operation_id FK
        string updated_at
        string created_at
    }
    CASH_MOVEMENTS {
        int id PK
        string occurred_at
        numeric amount_eur
        string direction
        string operation_id FK
        string document_id FK
        string updated_at
        string created_at
    }
    WALLETS {
        int id PK
        string alias
        string address UK
        string display_address
        bool is_active
        string deactivated_at
        string blocked_until
        string updated_at
        string created_at
    }
    WALLET_NETWORKS {
        int id PK
        int wallet_id FK
        int chain_id
    }
    WALLET_TOKENS {
        int id PK
        int wallet_id FK
        int token_id FK
    }
    BLOCKCHAIN_TRANSACTIONS {
        int id PK
        int chain_id
        string tx_hash
        int log_index
        int block_number
        string block_timestamp
        int token_id FK
        int asset_id FK
        int wallet_id FK
        string direction
        string amount
        string operation_id FK
        json raw_payload
        string updated_at
        string created_at
    }
    DOCUMENTS {
        string id PK
        string operation_id FK
        string original_filename
        string internal_filename UK
        string file_type
        int file_size
        string sha256
        string storage_path
        string uploaded_at
        string updated_at
        string created_at
    }
    TAX_LOTS {
        int id PK
        int asset_id FK
        string acquisition_date
        numeric quantity
        numeric remaining_quantity
        numeric cost_basis_eur
        numeric fee_eur
        string source_operation_id FK
        int source_blockchain_tx_id FK
        string status
        string updated_at
        string created_at
    }
    TAX_EVENTS {
        int id PK
        int tax_year
        string event_type
        string operation_id FK
        int acquisition_lot_id FK
        int disposal_blockchain_tx_id FK
        numeric gain_loss_eur
        string review_status
        json explanation
        string updated_at
        string created_at
    }
    SYNC_HISTORY {
        int id PK
        string source_type
        string provider
        int start_block
        int end_block
        string status
        json checkpoint
        string started_at
        string created_at
    }
    AUDIT_LOG {
        int id PK
        string entity_type
        string entity_id
        string action
        string actor
        json before_json
        json after_json
        string blocked_until
        string created_at
    }
    EXCHANGE_RATES {
        int id PK
        date rate_date
        string base_currency
        string quote_currency
        numeric rate
        string source
        string fetched_at
        string created_at
    }
    IMPORT_BATCHES {
        int id PK
        string source_type
        string provider
        string source_file
        int row_count
        int inserted_count
        int duplicate_count
        json summary_json
        string started_at
        string created_at
    }
    CATALOG_NETWORKS {
        int id PK
        int chain_id UK
        string name UK
        string explorer_url
        string rpc_url
        date sync_start_date
        bool activo
        string updated_at
        string created_at
    }
    CATALOG_TOKENS {
        int id PK
        int chain_id FK
        string contract_address
        string symbol
        int decimals
        string asset_code UK
        bool activo
        string updated_at
        string created_at
    }
    TRANSFER_LINKS {
        int id PK
        date link_date
        string notes
        bool is_active
        string deactivated_at
        string updated_at
        string created_at
    }
    RETENTION_BLOCKS {
        int id PK
        string entity_type UK
        string entity_id UK
        string blocked_until
        string reason
        string updated_at
        string created_at
    }
    TRANSFER_LINK_LEGS {
        int id PK
        int link_id FK
        string side
        int bank_transaction_id FK
        int cash_movement_id FK
        int blockchain_transaction_id FK
        string asset_code
        decimal eur_value
        decimal fx_rate_eur_usd
        date fx_rate_date
        string fx_source
        string fx_provider
    }
```

## Catálogo de tablas

Salvo indicación contraria, `id INTEGER PRIMARY KEY`, `created_at UTCDateTime NOT NULL` y las columnas marcadas `NOT NULL` coinciden con el esquema tras `238fe829d9b3_initial_schema.py`, `b7c4e91a2d05_generic_asset_amounts.py` y `c2f8a10b4e71_rename_native_issuance.py`, `d4e7b91c3a20_operation_commission_pct.py`, `f3a8c1d5e902_unified_wallets.py` y `a9d3e6f1c825_network_token_catalog.py`.

### 1. `assets`

Activo económico genérico: la condición de emisión nativa frente a puenteada vive en `tokens.is_native_issuance`.

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `code` | `String(32)` | `NOT NULL`, `UNIQUE` (`uq_assets_code`) |
| `name` | `String(128)` | `NOT NULL` |
| `asset_type` | `String(32)` | `NOT NULL` |
| `decimals` | `Integer` | `NOT NULL`, `default=6` |
| `economic_group` | `String(64)` | nullable |
| `notes` | `Text` | nullable |
| `created_at` | `UTCDateTime` | `NOT NULL` |

### 2. `tokens`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `chain_id` | `Integer` | `NOT NULL` |
| `contract_address` | `String(42)` | `NOT NULL` |
| `original_address` | `String(42)` | `NOT NULL` |
| `symbol` | `String(32)` | `NOT NULL` |
| `decimals` | `Integer` | `NOT NULL`, `default=6` |
| `asset_id` | `Integer` | `FK → assets.id`, nullable |
| `is_native_issuance` | `Boolean` | `NOT NULL`, `default=False` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_tokens_chain_contract (chain_id, contract_address)`.
- Check: `ck_tokens_decimals_non_negative (decimals >= 0)`.
- Lo referencian `wallet_tokens` (tokens que sigue cada cartera) y `blockchain_transactions`. Sin cambios de columnas en la unificación de carteras.
- `is_native_issuance` distingue un despliegue emitido por su emisor en esa red frente a un contrato puenteado o envuelto; permite excluir despliegues puenteados o envueltos del catálogo de tokens (`catalog_tokens`, sin columna equivalente en `tokens`).

### 3. `bank_accounts`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `provider` | `String(64)` | `NOT NULL` |
| `external_account_id` | `String(128)` | nullable |
| `name` | `String(128)` | `NOT NULL` |
| `iban_last4` | `String(4)` | nullable |
| `currency` | `String(8)` | `NOT NULL`, `default='EUR'` |
| `is_active` | `Boolean` | `NOT NULL`, `default=True` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_provider_external (provider, external_account_id)`.

### 4. `counterparties`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `name` | `String(128)` | `NOT NULL`, `UNIQUE` (`uq_counterparties_name`) |
| `reference` | `String(128)` | nullable |
| `kind` | `String(32)` | `NOT NULL`, `default='individual'` |
| `notes` | `Text` | nullable |
| `created_at` | `UTCDateTime` | `NOT NULL` |

### 5. `operations`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `String(36)` | PK (UUID) |
| `operation_type` | `String(64)` | `NOT NULL` |
| `status` | `String(32)` | `NOT NULL`, `default='pending'` |
| `occurred_at` | `UTCDateTime` | `NOT NULL` |
| `eur_amount` | `Numeric(20,2)` | nullable, `>= 0` |
| `crypto_amount` | `ExactDecimal(64)` | nullable, decimal canónico `>= 0` |
| `asset_id` | `Integer` | `FK → assets.id`, nullable |
| `exchange_rate` | `Numeric(20,10)` | nullable |
| `fee_eur` | `Numeric(20,2)` | nullable, `>= 0` |
| `fee_crypto` | `ExactDecimal(64)` | nullable, decimal canónico `>= 0` |
| `commission_pct` | `Numeric(10,6)` | nullable, `[0, 1)`; sustituye la comisión global por operación |
| `counterparty_id` | `Integer` | `FK → counterparties.id`, nullable |
| `tax_classification` | `String(64)` | `NOT NULL`, `default='unclassified'` |
| `tax_notes` | `Text` | nullable |
| `description` | `Text` | nullable |
| `notes` | `Text` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL`, `onupdate=utcnow` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índices: `ix_operations_occurred_at`, `ix_operations_operation_type`, `ix_operations_status`.
- Checks: `ck_operations_eur_amount_non_negative`, `ck_operations_crypto_amount_non_negative`, `ck_operations_fee_eur_non_negative`, `ck_operations_fee_crypto_non_negative` (todos con `IS NULL OR ... >= 0`) y `ck_operations_commission_pct_range` (`IS NULL OR (commission_pct >= 0 AND commission_pct < 1)`).

### 6. `payments`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `bank_transaction_id` | `Integer` | `FK → bank_transactions.id`, nullable |
| `cash_movement_id` | `Integer` | `FK → cash_movements.id`, nullable |
| `direction` | `String(16)` | `NOT NULL`, `IN ('incoming','outgoing')` |
| `amount_eur` | `Numeric(20,2)` | `NOT NULL`, `>= 0` |
| `currency` | `String(8)` | `NOT NULL`, `default='EUR'` |
| `value_date` | `Date` | nullable |
| `reference` | `String(255)` | nullable |
| `external_payment_id` | `String(128)` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Checks: `ck_payments_direction_valid`, `ck_payments_amount_non_negative`.

### 7. `bank_transactions`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `account_id` | `Integer` | `FK → bank_accounts.id`, `NOT NULL` |
| `import_batch_id` | `Integer` | `FK → import_batches.id`, nullable |
| `booking_date` | `Date` | `NOT NULL` |
| `value_date` | `Date` | nullable |
| `description` | `Text` | nullable |
| `counterparty_name` | `String(255)` | nullable |
| `counterparty_iban_masked` | `String(32)` | nullable |
| `reference` | `String(255)` | nullable |
| `amount_eur` | `Numeric(20,2)` | `NOT NULL` |
| `currency` | `String(8)` | `NOT NULL`, `default='EUR'` |
| `status` | `String(16)` | `NOT NULL`, `IN ('completed','pending')`, `default='completed'` |
| `direction` | `String(16)` | `NOT NULL`, `IN ('incoming','outgoing')`, `default='incoming'` |
| `classification` | `String(64)` | nullable |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `fingerprint` | `String(64)` | `NOT NULL` |
| `is_duplicate` | `Boolean` | `NOT NULL`, `default=False` |
| `raw_payload` | `JSON` | nullable |
| `imported_at` | `UTCDateTime` | `NOT NULL` |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índices: `uq_bank_transactions_fingerprint (fingerprint)` único, `ix_bank_transactions_booking_date`, `ix_bank_transactions_classification`. La migración `b1d9f4e6a720` retira el índice `uq_bank_transactions_account_provider_tx` y las columnas `provider`, `provider_tx_id`, `source_file` y `source_format`; la deduplicación queda en el índice de `fingerprint`.
- Checks: `ck_bank_transactions_status_valid`, `ck_bank_transactions_direction_valid`.

### 8. `cash_movements`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `occurred_at` | `UTCDateTime` | `NOT NULL` |
| `amount_eur` | `Numeric(20,2)` | `NOT NULL`, `> 0` |
| `direction` | `String(16)` | `NOT NULL`, `IN ('incoming','outgoing')` |
| `counterparty_reference` | `String(255)` | nullable |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `description` | `Text` | nullable |
| `document_id` | `String(36)` | `FK → documents.id`, nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índice: `ix_cash_movements_occurred_at`.
- Sin `receipt_number` ni `notes`: la migración `c5a2e8d1f473` retira esas columnas.
- Checks: `ck_cash_movements_direction_valid`, `ck_cash_movements_amount_positive`.

### 9. `wallets`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `alias` | `String(128)` | `NOT NULL` |
| `address` | `String(42)` | `NOT NULL`, en minúscula |
| `display_address` | `String(42)` | `NOT NULL` (checksum EIP-55) |
| `is_active` | `Boolean` | `NOT NULL`, `default=True` |
| `deactivated_at` | `UTCDateTime` | nullable |
| `blocked_until` | `UTCDateTime` | nullable, indexada |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_wallets_address (address)`.
- Check: `ck_wallets_address_lowercase (address = lower(address))`.
- Índice: `ix_wallets_blocked_until (blocked_until)`.
- Las redes y los tokens seguidos viven en `wallet_networks` y `wallet_tokens`; una cartera nueva en una red o con un token nuevo no requiere migración.
- `is_active` es `false` tras la baja confirmada; `blocked_until` fija el fin del bloqueo, calculado como el 31 de diciembre del sexto año natural posterior al año de la baja. Es un criterio prudencial de la persona: cuatro años de obligación legal y dos de margen, sin invocar RGPD 6.1.c ni 17.3.b como obligación. La cartera dada de baja no se borra hasta la purga explícita.

### 9a. `wallet_networks`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `wallet_id` | `Integer` | `FK → wallets.id`, `NOT NULL` |
| `chain_id` | `Integer` | `NOT NULL` |

- Única: `uq_wallet_networks_wallet_chain (wallet_id, chain_id)`.
- Check: `ck_wallet_networks_chain_id_positive (chain_id > 0)`.

### 9b. `wallet_tokens`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `wallet_id` | `Integer` | `FK → wallets.id`, `NOT NULL` |
| `token_id` | `Integer` | `FK → tokens.id`, `NOT NULL` |

- Única: `uq_wallet_tokens_wallet_token (wallet_id, token_id)`.
- La red del token se valida en el servicio contra las redes de la cartera, no con una restricción de base de datos.

### 10. `blockchain_transactions`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `chain_id` | `Integer` | `NOT NULL` |
| `tx_hash` | `String(66)` | `NOT NULL` |
| `log_index` | `Integer` | `NOT NULL` |
| `block_number` | `Integer` | `NOT NULL` |
| `block_timestamp` | `UTCDateTime` | `NOT NULL` |
| `token_id` | `Integer` | `FK → tokens.id`, `NOT NULL` |
| `asset_id` | `Integer` | `FK → assets.id`, `NOT NULL` |
| `wallet_id` | `Integer` | `FK → wallets.id`, `NOT NULL` |
| `direction` | `String(16)` | `NOT NULL`, `IN ('incoming','outgoing')` |
| `from_address` | `String(42)` | nullable |
| `to_address` | `String(42)` | nullable |
| `amount` | `ExactDecimal(64)` | `NOT NULL`, decimal canónico `>= 0` en unidades del token |
| `confirmation_status` | `String(32)` | `NOT NULL`, `default='confirmed'` |
| `confirmations` | `Integer` | `NOT NULL`, `default=0` |
| `reorged_at` | `UTCDateTime` | nullable |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `raw_payload` | `JSON` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_bctx_chain_hash_log (chain_id, tx_hash, log_index)`.
- Índices: `ix_bctx_chain_block (chain_id, block_number)`, `ix_bctx_wallet_id`, `ix_bctx_block_timestamp`.
- Checks: `ck_blockchain_transactions_amount_non_negative (amount >= 0)`, `ck_blockchain_transactions_direction_valid`.
- Escritura: Una transferencia entre carteras propias se guarda una sola vez, como `outgoing`, y queda fuera de los saldos.

### 11. `documents`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `String(36)` | PK (UUID) |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `bank_transaction_id` | `Integer` | `FK → bank_transactions.id`, nullable (`e7c4b2a9d310`) |
| `original_filename` | `String(255)` | `NOT NULL` |
| `internal_filename` | `String(255)` | `NOT NULL`, `UNIQUE` (`uq_documents_internal_filename`) |
| `file_type` | `String(32)` | `NOT NULL` |
| `mime_type` | `String(128)` | nullable |
| `file_size` | `Integer` | `NOT NULL` |
| `sha256` | `String(64)` | `NOT NULL` |
| `category` | `String(64)` | nullable |
| `description` | `Text` | nullable |
| `storage_path` | `String(512)` | `NOT NULL` |
| `uploaded_at` | `UTCDateTime` | `NOT NULL` |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índice: `ix_documents_bank_transaction_id (bank_transaction_id)`. Escritura: `operation_id` y `bank_transaction_id`, con asociación y desvinculación auditadas).

### 12. `tax_lots`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `asset_id` | `Integer` | `FK → assets.id`, `NOT NULL` |
| `acquisition_date` | `UTCDateTime` | `NOT NULL` |
| `quantity` | `ExactDecimal(64)` | `NOT NULL`, decimal canónico `> 0` |
| `remaining_quantity` | `ExactDecimal(64)` | `NOT NULL`, decimal canónico `>= 0` |
| `cost_basis_eur` | `Numeric(20,2)` | `NOT NULL` |
| `fee_eur` | `Numeric(20,2)` | `NOT NULL`, `default=0.00` |
| `fx_rate_eur_usd` | `Numeric(20,10)` | nullable |
| `fx_source` | `String(64)` | nullable |
| `fx_date` | `Date` | nullable |
| `source_operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `source_blockchain_tx_id` | `Integer` | `FK → blockchain_transactions.id`, nullable |
| `status` | `String(32)` | `NOT NULL`, `default='open'` |
| `notes` | `Text` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Checks: `ck_tax_lots_quantity_positive`, `ck_tax_lots_remaining_non_negative`.

### 13. `tax_events`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `tax_year` | `Integer` | `NOT NULL` |
| `event_type` | `String(64)` | `NOT NULL` |
| `operation_id` | `String(36)` | `FK → operations.id`, nullable |
| `acquisition_lot_id` | `Integer` | `FK → tax_lots.id`, nullable |
| `disposal_blockchain_tx_id` | `Integer` | `FK → blockchain_transactions.id`, nullable |
| `quantity` | `ExactDecimal(64)` | nullable, decimal canónico `>= 0` |
| `proceeds_eur` | `Numeric(20,2)` | nullable |
| `cost_basis_eur` | `Numeric(20,2)` | nullable |
| `fee_eur` | `Numeric(20,2)` | nullable |
| `gain_loss_eur` | `Numeric(20,2)` | nullable |
| `fx_rate_eur_usd` | `Numeric(20,10)` | nullable |
| `fx_source` | `String(64)` | nullable |
| `fx_date` | `Date` | nullable |
| `methodology` | `String(128)` | nullable |
| `explanation` | `JSON` | nullable |
| `review_status` | `String(32)` | `NOT NULL`, `default='pending'` |
| `updated_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índice: `ix_tax_events_tax_year`.
- Checks: `ck_tax_events_quantity_non_negative` (forma canónica `>= 0`, admite nulo), creado en la migración `f4c9b7a2e815` igual que los de `tax_lots`.

### 14. `sync_history`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `source_type` | `String(32)` | `NOT NULL` |
| `provider` | `String(64)` | nullable |
| `target` | `String(128)` | nullable |
| `start_block` | `Integer` | nullable |
| `end_block` | `Integer` | nullable |
| `status` | `String(32)` | `NOT NULL` |
| `records_inserted` | `Integer` | `NOT NULL`, `default=0` |
| `records_skipped` | `Integer` | `NOT NULL`, `default=0` |
| `error_summary` | `Text` | nullable |
| `checkpoint` | `JSON` | nullable |
| `started_at` | `UTCDateTime` | `NOT NULL` |
| `finished_at` | `UTCDateTime` | nullable |
| `created_at` | `UTCDateTime` | `NOT NULL` |

La tabla existe desde la migración inicial. La sincronización on-chain (implementada) escribe una fila por ejecución de red: en `checkpoint` guarda `start_date` (fecha de inicio registrada, que no cambia al modificar la configuración salvo rebobinado explícito) y `last_completed_block` (último bloque completado, desde el que se reanuda). `WalletService.reset_chain_sync` añade una fila con `checkpoint.reset=true` y `start_date` nuevo que invalida el `start_block` y el `last_completed_block` anteriores sin borrar transacciones. Una sincronización de red interrumpida cierra su fila con `status` `cancelled`, `finished_at` informado y `end_block` en el último bloque completado: sin lotes confirmados en esa ejecución vale el bloque desde el que reanudó, vacío solo si la red no tenía checkpoint previo. La fila escribe `last_completed_block` en su `checkpoint` solo cuando confirma un lote; sin él, la reanudación toma el `last_completed_block` del checkpoint previo más reciente. Las filas antiguas con `target` `wallet:<id>:<chain_id>` quedan como histórico y no gobiernan la reanudación. La parte bancaria registra cada sincronización AIS con `target` `bank:<...>`, `records_inserted` y `records_skipped`; el saldo EUR va en `import_batches.summary_json`.

La sesión AIS de Enable Banking escribe además filas con `source_type` `bank`, `provider` `enable_banking` y `status` `authorized` al crear la sesión, y `revoked` al eliminarla en `disconnect`; en `checkpoint` guarda `session_id`, que es un identificador de sesión de solo lectura y no una credencial bancaria ni un secreto (por eso se conserva en local), y, según el caso, `accounts` o `revoked_at`. Estas filas guardan el estado de la sesión y no son sincronizaciones de movimientos: el estado `success` solo lo escribe la sincronización de movimientos. La fecha de la última sincronización AIS correcta se toma de las filas con `source_type` `bank`, `status` `success`, `finished_at` informado y proveedor `enable_banking`; `operations/banking_sync_status.py` la muestra solo como información y no bloquea nada. Al cargar la sesión, la lectura toma la última fila con `checkpoint` no nulo, de modo que un `success` posterior no la pierde.

### 15. `audit_log`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `entity_type` | `String(64)` | `NOT NULL` |
| `entity_id` | `String(128)` | `NOT NULL` |
| `action` | `String(32)` | `NOT NULL` |
| `actor` | `String(64)` | `NOT NULL`, `default='local_user'` |
| `before_json` | `JSON` | nullable |
| `after_json` | `JSON` | nullable |
| `reason` | `Text` | nullable |
| `blocked_until` | `UTCDateTime` | nullable (bloqueo por baja y por rectificación) |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índices: `ix_audit_log_entity (entity_type, entity_id)`, `ix_audit_log_created_at`, `ix_audit_log_blocked_until (blocked_until)`.
- Una fila con `blocked_until` no nulo está bloqueada hasta esa fecha: no se muestra ni se lee en pantallas, servicios ni exportaciones. La purga borra las filas vencidas; deja un registro `purge` sin direcciones ni alias.

### 16. `exchange_rates`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `rate_date` | `Date` | `NOT NULL` |
| `base_currency` | `String(8)` | `NOT NULL` |
| `quote_currency` | `String(8)` | `NOT NULL` |
| `rate` | `Numeric(20,10)` | `NOT NULL`, `> 0` |
| `source` | `String(64)` | `NOT NULL` |
| `provider` | `String(64)` | nullable |
| `fetched_at` | `UTCDateTime` | `NOT NULL` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_rate_day_pair_source (rate_date, base_currency, quote_currency, source)`.
- Check: `ck_exchange_rates_rate_positive`.
- Fuentes: la configurada (`frankfurter` por defecto) y `manual`. Hay como mucho una fila `manual` por fecha; se guarda desde el apartado «Conciliación de tipos» del cuaderno de carteras, con cuatro decimales y `ROUND_HALF_UP`. Se usa cuando la fuente no responde o no tiene tipo, con la fecha igual o anterior, y sin red si `FX_RATE_SOURCE=manual`.

### 17. `import_batches`

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `source_type` | `String(32)` | `NOT NULL` |
| `provider` | `String(64)` | nullable |
| `source_file` | `String(255)` | nullable |
| `source_format` | `String(16)` | nullable |
| `row_count` | `Integer` | `NOT NULL`, `default=0` |
| `inserted_count` | `Integer` | `NOT NULL`, `default=0` |
| `duplicate_count` | `Integer` | `NOT NULL`, `default=0` |
| `started_at` | `UTCDateTime` | `NOT NULL` |
| `finished_at` | `UTCDateTime` | nullable |
| `summary_json` | `JSON` | nullable |
| `created_at` | `UTCDateTime` | `NOT NULL` |

La tabla existe desde la migración inicial; su uso para lotes de sincronización bancaria AIS corresponde a la sincronización bancaria AIS. Las filas de `import_batches` y `bank_transactions` creadas por la importación de extractos retirada se conservan como histórico, sin borrado automático ni columnas nuevas.

### 18. `catalog_networks`

Catálogo de redes que la aplicación reconoce. Guarda datos públicos de la red y la URL del RPC en `rpc_url` (puede incluir la clave de un nodo propio); no hay variables de entorno para los endpoints. Se crea y se siembra en la migración `a9d3e6f1c825_network_token_catalog.py` con Base (8453) y Polygon PoS (137).

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `chain_id` | `Integer` | `NOT NULL`, `UNIQUE` (`uq_catalog_networks_chain_id`) |
| `name` | `String(32)` | `NOT NULL`, `UNIQUE` (`uq_catalog_networks_name`) |
| `explorer_url` | `String(255)` | `NOT NULL`, esquema `https` validado por el servicio |
| `rpc_url` | `String(500)` | `NOT NULL`, URL `http` o `https` validada por el servicio |
| `sync_start_date` | `Date` | nullable; fecha de inicio de sincronización de la red; vacía = bloque 0 |
| `activo` | `Boolean` | `NOT NULL`, `default=True` |
| `updated_at` | `UTCDateTime` | `NOT NULL`, `onupdate=utcnow` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Check: `ck_catalog_networks_chain_id_positive (chain_id > 0)`.
- La baja es lógica: `activo=false`. La fila no se borra y las referencias de carteras, transacciones y sincronizaciones se conservan.
- Escritura desde `CatalogService` (`src/crypto_manager/operations/catalog.py`); cada alta, edición y baja se registra en `audit_log` con `entity_type` `catalog_network` y la URL del RPC enmascarada (sin clave).

### 19. `catalog_tokens`

Catálogo de contratos ERC-20 aceptados en una red del catálogo. Se siembra con los USDC de Base y Polygon PoS, con códigos de activo distintos (`USDC_BASE` y `USDC_POLYGON`).

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `chain_id` | `Integer` | `FK → catalog_networks.chain_id`, `NOT NULL`, indexada |
| `contract_address` | `String(42)` | `NOT NULL`, EIP-55 normalizada por el servicio |
| `symbol` | `String(32)` | `NOT NULL` |
| `decimals` | `Integer` | `NOT NULL` |
| `asset_code` | `String(32)` | `NOT NULL`, `UNIQUE` (`uq_catalog_tokens_asset_code`) |
| `activo` | `Boolean` | `NOT NULL`, `default=True` |
| `updated_at` | `UTCDateTime` | `NOT NULL`, `onupdate=utcnow` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Única: `uq_catalog_tokens_chain_contract (chain_id, contract_address)`.
- Checks: `ck_catalog_tokens_chain_id_positive (chain_id > 0)` y `ck_catalog_tokens_decimals_non_negative (decimals >= 0)`.
- No tiene relación ORM con `tokens` ni con `wallet_tokens`: el catálogo es una tabla de referencia y las filas operativas guardan los mismos valores que antes. `symbol`, `decimals` y `asset_code` son editables; una baja lógica se revierte dando de alta de nuevo la misma fila, sin duplicar el par red-contrato.
- La baja es lógica (`activo=false`), como en redes; un token dado de baja no admite altas de carteras ni sincronización.

### 20. `transfer_links`

Enlace entre una operación de entrada y una de salida que describen una misma transferencia. Lo escribe `TransferLinkService` (`src/crypto_manager/operations/transfer_links.py`) en una sola transacción, con su auditoría en `audit_log` (`entity_type` `transfer_link`). No tiene tipo, contraparte ni comisión.

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `link_date` | `Date` | `NOT NULL`, fecha local más tardía de los dos movimientos (Europe/Madrid) |
| `notes` | `Text` | `NOT NULL`, `server_default=''`; texto local de hasta 500 caracteres, validado por el servicio: rechaza NIF, DNI, NIE e IBAN (`NOTA_NO_VALIDA`) |
| `is_active` | `Boolean` | `NOT NULL`, `default=True` |
| `deactivated_at` | `UTCDateTime` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL`, `onupdate=utcnow` |
| `created_at` | `UTCDateTime` | `NOT NULL` |

- Índices: `ix_transfer_links_link_date (link_date)` e `ix_transfer_links_is_active (is_active)`.
- Sin CHECK propios. El beneficio de un enlace es entrada EUR menos salida EUR; no hay comisión que guardar.
- La nota no entra en `audit_log` (el asiento guarda `notes_changed`) ni en exportaciones. Conservación: seis años desde la última fecha de los dos movimientos enlazados (`link_date`), con el mismo criterio prudencial que carteras y efectivo (CL-11), con bloqueo y purga implementados en `RetentionService`.
- La baja es lógica: `is_active=false` y `deactivated_at`. La fila no se borra; sus movimientos dejan de contar como enlazados.

### 21. `transfer_link_legs`

Cada enlace tiene dos movimientos: uno de entrada (`incoming`) y otro de salida (`outgoing`), completos y con su valoración en EUR. El importe se lee del movimiento de origen (banco, efectivo o cartera) y no se guarda en el enlace.

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `link_id` | `Integer` | `FK → transfer_links.id`, `NOT NULL` |
| `side` | `String(8)` | `NOT NULL`, `IN ('incoming','outgoing')` |
| `bank_transaction_id` | `Integer` | `FK → bank_transactions.id`, nullable |
| `cash_movement_id` | `Integer` | `FK → cash_movements.id`, nullable |
| `blockchain_transaction_id` | `Integer` | `FK → blockchain_transactions.id`, nullable |
| `asset_code` | `String(32)` | `NOT NULL`; instantánea del activo del movimiento |
| `eur_value` | `Numeric(20,2)` | `NOT NULL` |
| `fx_rate_eur_usd` | `Numeric(20,10)` | `NOT NULL`, `> 0`; tipo EUR/USD redondeado a cuatro decimales (1 para EUR) |
| `fx_rate_date` | `Date` | `NOT NULL`; fecha del tipo aplicado (fecha local del movimiento para EUR) |
| `fx_source` | `String(32)` | `NOT NULL`: `eur`, `manual` o la fuente configurada |
| `fx_provider` | `String(64)` | nullable; proveedor del tipo EUR/USD |

- Única: `uq_transfer_link_legs_link_side (link_id, side)`: un enlace tiene como mucho un movimiento por sentido.
- Checks: `ck_transfer_link_legs_side_valid`, `ck_transfer_link_legs_one_source` (exactamente una de las tres referencias informada) y `ck_transfer_link_legs_fx_rate_positive (fx_rate_eur_usd > 0)`.
- Cada movimiento queda valorado al crear el enlace: el EUR vale por sí mismo con tipo 1 y `fx_source` `eur`; una stablecoin USD usa el tipo de su fecha (fuente configurada o manual). Sin tipo, la operación se rechaza con `SIN_TIPO_EUR` y no se guarda nada.
- No hay estado pendiente: el enlace solo existe con sus dos movimientos valorados y queda dentro de los totales desde su alta.

### 22. `retention_blocks`

Bloqueo RGPD genérico de una fila de cualquier tabla con datos personales, sin alterar el esquema
de esas tablas. `wallets` y `audit_log` guardan la marca en su propia columna `blocked_until` y no
crean fila aquí: las filas de auditoría con la marca quedan fuera de las lecturas y la purga las
destruye al vencer; la cartera recibe la marca en la baja lógica y `purge_expired_blocks` destruye
solo la cartera dada de baja con el plazo vencido, mientras que una cartera activa bloqueada sigue
en listados y saldos. Para las entidades con fila en esta tabla cuyas lecturas aplican
`active_filter`, mientras existe la fila quedan fuera de listados, saldos, detalles, recuentos del
resumen y exportaciones, y la purga explícita y confirmada (`RetentionService.purge_expired`) las
destruye al vencer `blocked_until`. `counterparties`, `payments`, `import_batches` y `sync_history`
aceptan la marca pero no tienen listado en la UI y las lecturas de traza, como
`operations/banking_sync_status.py:40`, no aplican el filtro. Al purgar un
movimiento de efectivo o bancario vencido, primero se desactivan los enlaces activos de los que es
pata y se eliminan todas sus patas. Los resultados por periodo de `aggregate_profit` no filtran
enlaces por retención: los totales se conservan con todos los movimientos reales.

| Columna | Tipo | Restricción |
| --- | --- | --- |
| `id` | `Integer` | PK |
| `entity_type` | `String(64)` | `NOT NULL`, `UNIQUE` con `entity_id` (`uq_retention_blocks_entity`) |
| `entity_id` | `String(128)` | `NOT NULL` |
| `blocked_until` | `UTCDateTime` | nullable; sin fecha no se purga automáticamente |
| `reason` | `Text` | nullable |
| `updated_at` | `UTCDateTime` | `NOT NULL`, `onupdate=utcnow` |

- Índice: `ix_retention_blocks_blocked_until (blocked_until)`. No tiene FK: `entity_type` nombra la
  tabla y `entity_id` la clave primaria como texto, para servir a claves `Integer` y `String`.
- La aplican `RetentionService.block_entity` —que enruta `wallets` y `audit_log` a su columna
  `blocked_until` propia sin crear fila aquí— y `RetentionService.block_due` (plazo prudencial de
  seis años para efectivo, enlaces y su auditoría). `active_filter` e `is_blocked` filtran listados,
  el detalle de operaciones, los recuentos del resumen, los documentos de la ficha bancaria, las
  consultas y las exportaciones.

**Convenciones de tipo**

- `UTCDateTime` (`src/crypto_manager/models/types.py`) es un `TypeDecorator` sobre `String(40)`: guarda ISO-8601 UTC con sufijo `Z` (`iso_utc`) y devuelve `datetime` aware en UTC.
- `ExactDecimal` (`src/crypto_manager/models/types.py`) es un `TypeDecorator` sobre `String(64)`: guarda `Decimal` como cadena decimal canónica no negativa `[0-9]+(\.[0-9]+)?` sin pasar por `float`, tanto en el tipo como en un CHECK de base. SQLite interpreta `Numeric` con coma flotante y perdía precisión a 18 decimales; por eso `operations.crypto_amount`, `operations.fee_crypto`, `blockchain_transactions.amount`, `tax_lots.quantity`, `tax_lots.remaining_quantity` y `tax_events.quantity` usan `ExactDecimal(64)`.
- `created_at: UTCDateTime NOT NULL` está declarado en `Base` (`src/crypto_manager/models/base.py`) y presente en **todas** las tablas.
- `updated_at: UTCDateTime NOT NULL` figura en las tablas que admiten corrección (`operations`, `payments`, `bank_transactions`, `cash_movements`, `wallets`, `blockchain_transactions`, `documents`, `tax_lots`, `tax_events`, `catalog_networks`, `catalog_tokens`, `transfer_links`, `retention_blocks`), con `default=utcnow` y `onupdate=utcnow`.
- Importes EUR y tipos de cambio siguen en `Numeric(20,2)` y `Numeric(20,10)` y se validan a su escala en los esquemas Pydantic antes de escribir; SQLite los guarda con afinidad numérica. No existe ninguna columna declarada `FLOAT` o `REAL`. El filtro de importe del explorador de carteras (`WalletTransactionFilter.amount`) admite hasta 64 decimales, coherente con la columna `ExactDecimal(64)`, y la interfaz normaliza la coma decimal antes de construir el `Decimal`.
- Campos `JSON` (`raw_payload`, `before_json`, `after_json`, `summary_json`, `checkpoint`, `explanation`) usan el serializador determinista `dumps_json` de `models/types.py`.
- Convención de nombres de restricciones en `Base.metadata`: `pk_<tabla>`, `uq_<tabla>_<columna>`, `ck_<tabla>_<nombre>`, `fk_<tabla>_<columna>_<tabla_ref>`, `ix_<columna>`.

## Finalidad y conservación de datos personales (RGPD 5)

Esta tabla declara la finalidad de cada campo con datos personales o identificables y la conservación vigente. Documenta el diseño del esquema. Las carteras tienen bloqueo y purga por llamada explícita: la baja y la rectificación bloquean los datos hasta el 31 de diciembre del sexto año natural posterior al año del evento, y después la purga los destruye. Los movimientos de efectivo y sus asientos de `audit_log` tienen el mismo criterio de seis años desde cada evento, como criterio prudencial, con bloqueo y purga implementados en `RetentionService`. Los enlaces de transferencia y su nota tienen el mismo plazo desde la última fecha de sus dos movimientos (CL-11), también con bloqueo y purga implementados. Al purgar un efectivo o un bancario bloqueado y vencido con patas de enlace, `desactivar_enlaces_por_purga` da de baja el enlace con asiento `deactivate` y elimina todas sus patas antes de borrar el movimiento; la purga bancaria conserva la ficha `documents` y su fichero en disco y anula solo la referencia. Cualquier otra fila personal puede bloquearse y purgarse con confirmación explícita: `wallets` y `audit_log` guardan la marca en su propia columna `blocked_until`, sin fila en `retention_blocks`, y las demás tablas usan `retention_blocks`. Las tablas sin criterio propio no tienen un plazo automático configurado y quedan ligadas a la política de conservación documentada.

| Tabla | Campos con datos personales o identificables | Finalidad | Conservación |
| --- | --- | --- | --- |
| `operations` | `counterparty_id`, `description`, `notes`, `tax_notes` | Registrar y corregir operaciones patrimoniales del titular y preparar información fiscal. | Permanece mientras exista la operación; bloqueada por retención, queda fuera de listados, detalle y recuentos del resumen; el plazo fiscal se fijará pendiente. |
| `counterparties` | `name`, `reference`, `notes` | Identificar de forma mínima mediante un alias elegido por el titular. | Permanece mientras exista la operación vinculada; política confirmada de alias y sin NIF (`CounterpartyService` rechaza DNI/NIE). Los enlaces ya no crean alias nuevos; los alias guardados antes no se tratan, sin manejo histórico porque no hay datos reales en desarrollo. |
| `cash_movements` | `counterparty_reference`, `description` | Registrar entradas y salidas de efectivo en EUR y su justificación. | Criterio prudencial: se conservan seis años desde cada evento (alta o corrección), hasta el 31 de diciembre del sexto año natural posterior; después se bloquean y se destruyen por purga explícita, con el bloqueo y la purga implementados en `RetentionService`. Si el movimiento es pata de un enlace activo, la purga da de baja el enlace con asiento `deactivate` y elimina todas sus patas antes de borrarlo. El plazo fiscal se fijará pendiente. |
| `bank_transactions` | `counterparty_name`, `counterparty_iban_masked`, `description`, `reference`, `raw_payload` | Conservar el payload y la referencia original de los movimientos leídos de Revolut por AIS . | `raw_payload` se conserva sin sobrescritura; no hay borrado automático. |
| `documents` | `original_filename`, `description`, `storage_path`, `sha256`, `bank_transaction_id` | Asociar justificantes a operaciones y a movimientos bancarios y verificar su integridad. | Fichero `0600` en `private_documents/`; baja solo con `confirm_delete=True` y asiento en `audit_log`. |
| `audit_log` | `entity_id`, `before_json`, `after_json`, `reason`, `actor` | Conservar el estado previo y posterior de altas, correcciones y bajas confirmadas. | Registro de traza en la base local, sin secretos. Las filas de carteras (`create`, `update`, `deactivate`) quedan bloqueadas (`blocked_until`) y se destruyen con la purga; los asientos de `cash_movement` siguen el criterio de seis años desde cada evento. La migración `c5a2e8d1f473` quitó las claves `receipt_number` y `notes` de sus `before_json` y `after_json` y añadió un asiento de limpieza sin valores; `a7e1c3d9b502` enmascaró las claves RPC de los asientos `catalog_network` y `CatalogService` ya no las escribe. Las exportaciones dejan asientos `action='export'` con recuento y formato, sin valores personales. |
| `wallets` | `alias`, `address`, `display_address` | Identificar direcciones propias para la sincronización on-chain y la trazabilidad fiscal (registro en `wallet_registry`). | Activa mientras no se dé de baja; la baja confirmada la bloquea hasta el vencimiento del plazo y la purga la destruye. No guarda claves privadas. |
| `wallet_networks` | `wallet_id` (vincula con la cartera) | Registrar las redes que sigue cada cartera. | Se bloquea con la cartera y se destruye con la purga. |
| `wallet_tokens` | `wallet_id` (vincula con la cartera) | Registrar los tokens que sigue cada cartera. | Se bloquea con la cartera y se destruye con la purga. |
| `bank_accounts` | `name`, `iban_last4`, `external_account_id` | Identificar la cuenta propia de Revolut en AIS sin guardar el IBAN completo. | Permanece mientras la cuenta esté activa; no hay borrado automático. |
| `payments` | `reference`, `external_payment_id` | Relacionar pagos con movimientos de banca o efectivo y trazar su referencia externa (uso previsto para la conciliación pendiente). | Permanece mientras exista la operación vinculada; sin borrado automático. |
| `import_batches` | `source_file`, `summary_json` | Registrar el origen, el resumen y el saldo EUR de cada lote bancario AIS . | Permanece como traza de lotes; sin borrado automático. |
| `catalog_networks` | Nombre, explorador, fecha de inicio y URL del RPC de redes públicas; la URL puede incluir la clave de un nodo propio | Describir las redes que la aplicación reconoce, desde cuándo sincroniza y el extremo RPC que consulta. | Permanece como referencia; la baja es lógica (`activo=false`) y no borra filas. |
| `catalog_tokens` | Sin datos personales: contratos ERC-20 públicos y su código de activo | Describir los contratos aceptados por red; no identifica a ninguna persona. | Permanece como referencia; la baja es lógica (`activo=false`) y no borra filas. |
| `transfer_links` | `notes` (texto local sin NIF, DNI, NIE ni IBAN, validado por el servicio), `link_date` | Enlazar una entrada con una salida de una misma transferencia y calcular su resultado por periodo; la nota guarda el contexto. Combina en un único registro movimientos de banco, efectivo y carteras del titular, sin perfilado ni cesiones. | Seis años desde la última fecha de los dos movimientos enlazados (CL-11); carteras y efectivo tienen el mismo plazo, pero lo cuentan desde cada evento. El bloqueo y la purga explícita están implementados en `RetentionService` (CL-05, CL-10); la baja es lógica (`is_active=false`) y no borra filas. La nota no entra en `audit_log` ni en exportaciones. |
| `transfer_link_legs` | Sin datos personales directos: referencias a movimientos de banco, efectivo o carteras, importes, tipos y precios | Registrar el importe enlazado de cada movimiento y su valoración en EUR, con el tipo o precio aplicado y su origen. | Siguen el plazo de `transfer_links`: se eliminan con la purga del enlace o, si son pata de un efectivo o bancario purgado, las elimina `desactivar_enlaces_por_purga` tras dar de baja el enlace con asiento `deactivate`. |
| `sync_history` | `error_summary`, `checkpoint`, `target` | Registrar el estado y los puntos de control de sincronizaciones de red , sin secretos. En las filas AIS, `checkpoint.session_id` es un identificador de sesión de solo lectura, no una credencial bancaria ni un secreto; por eso se conserva en local. | Permanece como traza de sincronización; sin borrado automático, salvo las filas `wallet:<id>:<chain_id>` de una cartera purgada. |
| `blockchain_transactions` | `from_address`, `to_address`, `raw_payload` | Registrar transferencias ERC-20 de las carteras propias para la trazabilidad fiscal . | Permanece como traza on-chain local; los datos de contraparte no entran en exportaciones. Al dar de baja la cartera, sus transacciones quedan fuera de los listados, que solo muestran carteras activas, y la purga las borra al vencer el bloqueo de una cartera dada de baja; una cartera activa bloqueada sigue visible. Antes de borrarlas, la purga anula las referencias fiscales a esas transacciones (`tax_lots.source_blockchain_tx_id` y `tax_events.disposal_blockchain_tx_id`, con `NULL`); las filas fiscales se conservan. |
