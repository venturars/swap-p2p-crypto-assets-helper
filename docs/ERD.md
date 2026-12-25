# Modelo entidad-relación

El esquema vive en SQLite y se crea exclusivamente mediante migraciones Alembic. Todos los importes monetarios y cantidades de activo usan `Decimal` (columnas `NUMERIC` con precisión declarada en SQLAlchemy); está prohibido `FLOAT` y `REAL`. Las fechas se guardan en UTC/fecha civil según corresponda, con `DateTime(timezone=False)` normalizado a UTC para instantes y `Date` para fecha civil de operación o valor.

## Diagrama Mermaid

```mermaid
erDiagram
    ASSETS ||--o{ TOKENS : "se despliega como"
    ASSETS ||--o{ OPERATIONS : "origen o destino"
    ASSETS ||--o{ TAX_LOTS : "lote de"
    TOKENS ||--o{ BLOCKCHAIN_TRANSACTIONS : "registra transferencias de"
    WALLETS ||--o{ BLOCKCHAIN_TRANSACTIONS : "envía o recibe"
    BANK_ACCOUNTS ||--o{ BANK_TRANSACTIONS : "extracto de"
    IMPORT_BATCHES ||--o{ BANK_TRANSACTIONS : "importa"
    IMPORT_BATCHES ||--o{ CASH_MOVEMENTS : "importa"
    IMPORT_BATCHES ||--o{ EXCHANGE_RATES : "importa"
    COUNTERPARTIES ||--o{ CASH_MOVEMENTS : "contraparte de"
    COUNTERPARTIES ||--o{ OPERATIONS : "contraparte de"
    OPERATIONS ||--o{ PAYMENTS : "se liquida con"
    OPERATIONS ||--o{ TAX_EVENTS : "genera"
    OPERATIONS ||--o{ TAX_LOTS : "adquisición de"
    BANK_TRANSACTIONS ||--o{ PAYMENTS : "liquidación bancaria"
    CASH_MOVEMENTS ||--o{ PAYMENTS : "liquidación en efectivo"
    BLOCKCHAIN_TRANSACTIONS ||--o{ PAYMENTS : "liquidación on-chain"
    DOCUMENTS ||--o{ CASH_MOVEMENTS : "justifica"
    OPERATIONS ||--o{ DOCUMENTS : "justifica"
    SYNC_HISTORY ||--o{ BLOCKCHAIN_TRANSACTIONS : "cubre"

    ASSETS {
        int id PK
        string codigo UK
        string nombre
        string clase
        string simbolo
        int decimales
    }
    TOKENS {
        int id PK
        int asset_id FK
        int chain_id
        string contract_address
        int decimales
        string emisor
    }
    WALLETS {
        int id PK
        string direccion
        int cadena_id
        string etiqueta
        string tipo
    }
    BANK_ACCOUNTS {
        int id PK
        string iban_hash
        string alias
        string entidad
        string moneda
    }
    COUNTERPARTIES {
        int id PK
        string nombre_alias
        string tipo
        string notas
    }
    IMPORT_BATCHES {
        int id PK
        string fuente
        string formato
        string sha256
        string estado
    }
    BANK_TRANSACTIONS {
        int id PK
        int bank_account_id FK
        int import_batch_id FK
        date fecha_valor
        numeric importe
        string hash_fila
    }
    CASH_MOVEMENTS {
        int id PK
        int contraparte_id FK
        int documento_id FK
        int import_batch_id FK
        date fecha
        numeric importe
        string hash_fila
    }
    BLOCKCHAIN_TRANSACTIONS {
        int id PK
        int token_id FK
        int wallet_id FK
        int sync_history_id FK
        int bloque
        string tx_hash
        int log_index
        numeric valor_token
    }
    OPERATIONS {
        int id PK
        date fecha_entrega
        string tipo
        int asset_origen_id FK
        int asset_destino_id FK
        int contraparte_id FK
        numeric valor_eur
        string hash_canonical
    }
    PAYMENTS {
        int id PK
        int operation_id FK
        int bank_transaction_id FK
        int cash_movement_id FK
        int blockchain_transaction_id FK
        numeric importe
    }
    DOCUMENTS {
        int id PK
        string ruta_relativa
        string mime_type
        string sha256
        int tamano_bytes
    }
    EXCHANGE_RATES {
        int id PK
        date fecha
        string base
        string quote
        numeric tasa
        string fuente
    }
    TAX_LOTS {
        int id PK
        int asset_id FK
        int operation_id_adquisicion FK
        numeric cantidad_disponible
        numeric coste_adquisicion_eur
    }
    TAX_EVENTS {
        int id PK
        int operation_id FK
        int ejercicio
        string tipo_evento
        numeric importe_ganancia_eur
        numeric importe_perdida_eur
    }
    SYNC_HISTORY {
        int id PK
        string fuente
        int bloque_desde
        int bloque_hasta
        string estado
    }
    AUDIT_LOG {
        int id PK
        string entidad_tipo
        int entidad_id
        string accion
        datetime creado_en
    }
```

## Catálogo de tablas

Convención común a todas las tablas: `id INTEGER PRIMARY KEY` autoincremental, `creado_en DATETIME NOT NULL` (UTC), `actualizado_en DATETIME NULL` solo en tablas de control (nunca en registros financieros originales). Los índices indicados se crean en la migración inicial o en la migración que añade la columna.

### 1. `assets`

Catálogo de bienes económicos. USDC es un único `asset` aunque tenga contratos en dos cadenas.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `codigo` | `VARCHAR(32)` | `UNIQUE`, `NOT NULL` | `EUR`, `USD`, `USDC`, `EFECTIVO_EUR` |
| `nombre` | `VARCHAR(120)` | `NOT NULL` | |
| `clase` | `VARCHAR(16)` | `NOT NULL` | `FIAT`, `CRYPTO`, `EFECTIVO` |
| `simbolo` | `VARCHAR(12)` | `NOT NULL` | |
| `decimales` | `SMALLINT` | `NOT NULL` | 2 para EUR, 6 para USDC |
| `activo` | `BOOLEAN` | `NOT NULL DEFAULT TRUE` | Baja lógica sin borrado |

### 2. `tokens`

Despliegue de un `asset` en una red concreta. Direcciones nativas verificadas de Circle: Base `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913` (chain 8453), Polygon PoS `0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359` (chain 137).

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `asset_id` | `INTEGER` | `FK → assets.id`, `NOT NULL` | |
| `chain_id` | `INTEGER` | `NOT NULL` | 8453, 137 |
| `contract_address` | `VARCHAR(42)` | `NOT NULL` | Checksum EIP-55 |
| `decimales` | `SMALLINT` | `NOT NULL` | 6 para USDC |
| `emisor` | `VARCHAR(80)` | `NULL` | `Circle` |

- **Única:** `(chain_id, contract_address)`.
- **Índice:** `ix_tokens_asset_id`.

### 3. `wallets`

Direcciones propias del titular, sin claves privadas.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `direccion` | `VARCHAR(42)` | `NOT NULL` | Checksum EIP-55 |
| `cadena_id` | `INTEGER` | `NOT NULL` | |
| `etiqueta` | `VARCHAR(120)` | `NOT NULL` | Alias local |
| `tipo` | `VARCHAR(24)` | `NOT NULL` | `AUTO_CUSTODIA`, `OTRO` |

- **Única:** `(direccion, cadena_id)`.

### 4. `bank_accounts`

Cuentas bancarias del titular. Solo se guarda un hash del IBAN, nunca el IBAN completo ni credenciales.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `iban_hash` | `CHAR(64)` | `NOT NULL` | SHA-256 del IBAN normalizado |
| `iban_mask` | `VARCHAR(8)` | `NULL` | Últimos 4 caracteres para identificar en UI |
| `alias` | `VARCHAR(80)` | `NOT NULL` | |
| `entidad` | `VARCHAR(80)` | `NOT NULL` | `Revolut España` |
| `moneda` | `VARCHAR(3)` | `NOT NULL` | ISO 4217 |

- **Única:** `(iban_hash, entidad)`.
- **Índice:** `ix_bank_accounts_entidad`.

### 5. `counterparties`

Terceros de operaciones personales. Sin NIF/DNI salvo decisión futura y base jurídica documentada.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `nombre_alias` | `VARCHAR(120)` | `UNIQUE`, `NOT NULL` | Alias elegido por el titular |
| `tipo` | `VARCHAR(24)` | `NOT NULL` | `PERSONA`, `EMPRESA`, `PROPIO` |
| `notas` | `TEXT` | `NULL` | Sin datos sensibles |

### 6. `import_batches`

Lote de importación CSV/XLSX o de carga manual. Permite trazabilidad y repetición segura.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `fuente` | `VARCHAR(40)` | `NOT NULL` | `REVOLUT_CSV`, `EFECTIVO`, `FX_MANUAL` |
| `formato` | `VARCHAR(16)` | `NOT NULL` | `CSV`, `XLSX`, `MANUAL` |
| `fichero_nombre` | `VARCHAR(255)` | `NULL` | Nombre original saneado |
| `sha256` | `CHAR(64)` | `NOT NULL` | Hash del contenido del fichero |
| `filas_leidas` | `INTEGER` | `NOT NULL` | |
| `filas_aceptadas` | `INTEGER` | `NOT NULL` | |
| `filas_rechazadas` | `INTEGER` | `NOT NULL` | |
| `estado` | `VARCHAR(24)` | `NOT NULL` | `VALIDADO`, `APLICADO`, `RECHAZADO` |
| `detalle_errores` | `TEXT` | `NULL` | Sin secretos ni datos personales |

- **Única:** `(fuente, sha256)` para evitar reimportar el mismo fichero.
- **Índice:** `ix_import_batches_creado_en`.

### 7. `bank_transactions`

Movimientos importados de extractos bancarios. Registro original inmutable.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `bank_account_id` | `INTEGER` | `FK → bank_accounts.id`, `NOT NULL` | |
| `import_batch_id` | `INTEGER` | `FK → import_batches.id`, `NOT NULL` | |
| `fecha_operacion` | `DATE` | `NOT NULL` | |
| `fecha_valor` | `DATE` | `NULL` | |
| `importe` | `NUMERIC(20,2)` | `NOT NULL` | Signo: positivo entrada, negativo salida |
| `moneda` | `VARCHAR(3)` | `NOT NULL` | |
| `saldo_post` | `NUMERIC(20,2)` | `NULL` | Si figura en el extracto |
| `concepto` | `VARCHAR(500)` | `NULL` | Concepto normalizado del extracto |
| `referencia_externa` | `VARCHAR(120)` | `NULL` | ID del extracto si existe |
| `hash_fila` | `CHAR(64)` | `NOT NULL` | SHA-256 canónico de la fila original |

- **Única:** `(bank_account_id, hash_fila)`.
- **Índices:** `ix_bank_transactions_fecha_valor`, `ix_bank_transactions_import_batch_id`.

### 8. `cash_movements`

Entradas y salidas de efectivo en EUR, declaradas por el titular o importadas. Registro original inmutable.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `fecha` | `DATE` | `NOT NULL` | Fecha civil del movimiento |
| `importe` | `NUMERIC(20,2)` | `NOT NULL` | Siempre positivo; `sentido` da el signo |
| `moneda` | `VARCHAR(3)` | `NOT NULL DEFAULT 'EUR'` | |
| `sentido` | `VARCHAR(8)` | `NOT NULL` | `ENTRADA`, `SALIDA` |
| `contraparte_id` | `INTEGER` | `FK → counterparties.id`, `NULL` | |
| `documento_id` | `INTEGER` | `FK → documents.id`, `NULL` | Justificante opcional |
| `import_batch_id` | `INTEGER` | `FK → import_batches.id`, `NULL` | |
| `descripcion` | `VARCHAR(500)` | `NULL` | |
| `hash_fila` | `CHAR(64)` | `NOT NULL` | SHA-256 canónico de la fila |

- **Única:** `(fecha, importe, sentido, hash_fila)`.
- **Índices:** `ix_cash_movements_fecha`, `ix_cash_movements_contraparte_id`.

### 9. `blockchain_transactions`

Eventos `Transfer` ERC-20 de tokens configurados, obtenidos por RPC de solo lectura. Inmutable.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `token_id` | `INTEGER` | `FK → tokens.id`, `NOT NULL` | |
| `wallet_id` | `INTEGER` | `FK → wallets.id`, `NULL` | Cartera propia implicada, si aplica |
| `sync_history_id` | `INTEGER` | `FK → sync_history.id`, `NOT NULL` | |
| `tx_hash` | `CHAR(66)` | `NOT NULL` | `0x` + 64 hex |
| `log_index` | `INTEGER` | `NOT NULL` | Posición del log en la transacción |
| `chain_id` | `INTEGER` | `NOT NULL` | Denormalizado para consultas por red |
| `bloque` | `INTEGER` | `NOT NULL` | |
| `fecha_bloque` | `DATETIME` | `NOT NULL` | UTC |
| `from_address` | `VARCHAR(42)` | `NOT NULL` | |
| `to_address` | `VARCHAR(42)` | `NOT NULL` | |
| `valor_token` | `NUMERIC(38,18)` | `NOT NULL` | Importe en unidades del token, sin float |
| `direccionalidad` | `VARCHAR(12)` | `NOT NULL` | `ENTRADA`, `SALIDA`, `INTERNO` |

- **Única:** `(chain_id, tx_hash, log_index)`.
- **Índices:** `ix_blockchain_transactions_wallet_fecha`, `ix_blockchain_transactions_bloque`, `ix_blockchain_transactions_token_id`.

### 10. `operations`

Hecho patrimonial registrado por el titular: compra, venta, permuta, transferencia, pago o gasto. Inmutable en sus campos financieros.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `fecha_entrega` | `DATE` | `NOT NULL` | Fecha de entrega del bien: determina el ejercicio fiscal |
| `fecha_liquidacion` | `DATE` | `NULL` | Fecha de percepción del precio, si difiere |
| `tipo` | `VARCHAR(20)` | `NOT NULL` | `COMPRA`, `VENTA`, `PERMUTA`, `TRANSFERENCIA`, `PAGO`, `INGRESO`, `GASTO` |
| `asset_origen_id` | `INTEGER` | `FK → assets.id`, `NOT NULL` | |
| `cantidad_origen` | `NUMERIC(38,18)` | `NOT NULL` | |
| `asset_destino_id` | `INTEGER` | `FK → assets.id`, `NULL` | |
| `cantidad_destino` | `NUMERIC(38,18)` | `NULL` | |
| `valor_eur` | `NUMERIC(20,2)` | `NOT NULL` | Contravalor EUR de la transmisión o adquisición |
| `gasto_eur` | `NUMERIC(20,2)` | `NOT NULL DEFAULT 0` | Comisiones y gastos directamente relacionados |
| `contraparte_id` | `INTEGER` | `FK → counterparties.id`, `NULL` | |
| `origen` | `VARCHAR(24)` | `NOT NULL` | `MANUAL`, `REVOLUT_CSV`, `EFECTIVO`, `BLOCKCHAIN` |
| `estado` | `VARCHAR(16)` | `NOT NULL DEFAULT 'REGISTRADA'` | `REGISTRADA`, `CONCILIADA`, `RECTIFICADA` |
| `nota` | `TEXT` | `NULL` | |
| `operacion_rectifica_id` | `INTEGER` | `FK → operations.id`, `NULL` | Corrección por asiento nuevo, nunca UPDATE |
| `hash_canonical` | `CHAR(64)` | `NOT NULL` | Idempotencia por origen |

- **Única:** `(origen, hash_canonical)`.
- **Índices:** `ix_operations_fecha_entrega`, `ix_operations_tipo`, `ix_operations_asset_origen_id`.

### 11. `payments`

Vínculo entre una operación y el medio o medios con los que se liquidó. Una operación puede tener varios pagos y un movimiento original puede liquidar una sola operación.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `operation_id` | `INTEGER` | `FK → operations.id`, `NOT NULL` | |
| `medio` | `VARCHAR(24)` | `NOT NULL` | `REVOLUT`, `EFECTIVO`, `BLOCKCHAIN`, `OTRO` |
| `bank_transaction_id` | `INTEGER` | `FK → bank_transactions.id`, `NULL` | |
| `cash_movement_id` | `INTEGER` | `FK → cash_movements.id`, `NULL` | |
| `blockchain_transaction_id` | `INTEGER` | `FK → blockchain_transactions.id`, `NULL` | |
| `importe` | `NUMERIC(20,2)` | `NOT NULL` | |
| `moneda` | `VARCHAR(3)` | `NOT NULL` | |
| `fecha` | `DATE` | `NOT NULL` | |

- **Check:** exactamente una de las tres FKs de movimiento no nula cuando `medio != OTRO`.
- **Únicas:** `uq_payments_bank_tx` sobre `bank_transaction_id` (donde no nulo), `uq_payments_cash` sobre `cash_movement_id`, `uq_payments_chain` sobre `blockchain_transaction_id`.
- **Índice:** `ix_payments_operation_id`.

### 12. `documents`

Metadatos de justificantes guardados en almacenamiento privado local (`private_documents/`, configurable en `Settings.documents_dir`).

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `nombre_original` | `VARCHAR(255)` | `NOT NULL` | Solo para mostrar; nunca se usa como ruta |
| `ruta_relativa` | `VARCHAR(255)` | `UNIQUE`, `NOT NULL` | `<uuid>.<ext>` dentro de `private_documents/` |
| `mime_type` | `VARCHAR(100)` | `NOT NULL` | Detectado por cabecera de bytes |
| `tamano_bytes` | `INTEGER` | `NOT NULL` | Límite configurado (10 MB por defecto) |
| `sha256` | `CHAR(64)` | `NOT NULL` | Integridad del fichero |
| `fecha_documento` | `DATE` | `NULL` | |
| `tipo_documento` | `VARCHAR(40)` | `NOT NULL` | `EXTRACTO`, `JUSTIFICANTE`, `FACTURA`, `OTRO` |
| `entidad_tipo` | `VARCHAR(40)` | `NULL` | `operations`, `cash_movements`, etc. |
| `entidad_id` | `INTEGER` | `NULL` | Sin FK polimórfica; integridad en aplicación |

- **Índices:** `ix_documents_sha256`, `ix_documents_entidad`.

### 13. `exchange_rates`

Tipos de cambio con fecha, par y fuente. Permite modo sin red: introducción manual o caché local.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `fecha` | `DATE` | `NOT NULL` | Fecha de publicación de la referencia |
| `base` | `VARCHAR(3)` | `NOT NULL` | |
| `quote` | `VARCHAR(3)` | `NOT NULL` | |
| `tasa` | `NUMERIC(28,12)` | `NOT NULL` | `1 base = tasa quote` |
| `fuente` | `VARCHAR(32)` | `NOT NULL` | `FRANKFURTER_ECB`, `BCE`, `MANUAL` |
| `import_batch_id` | `INTEGER` | `FK → import_batches.id`, `NULL` | |

- **Única:** `(fecha, base, quote, fuente)`.
- **Índice:** `ix_exchange_rates_par_fecha` sobre `(base, quote, fecha)`.

### 14. `tax_lots`

Lotes de adquisición consumidos por FIFO para activos homogéneos. Se generan con cada adquisición y se agotan altransmitir.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `asset_id` | `INTEGER` | `FK → assets.id`, `NOT NULL` | |
| `operation_id_adquisicion` | `INTEGER` | `FK → operations.id`, `NOT NULL`, `UNIQUE` | Un lote por adquisición |
| `fecha_adquisicion` | `DATE` | `NOT NULL` | Orden FIFO |
| `cantidad_inicial` | `NUMERIC(38,18)` | `NOT NULL` | |
| `cantidad_disponible` | `NUMERIC(38,18)` | `NOT NULL` | `>= 0` por check |
| `coste_adquisicion_eur` | `NUMERIC(20,2)` | `NOT NULL` | |
| `gasto_adquisicion_eur` | `NUMERIC(20,2)` | `NOT NULL DEFAULT 0` | |
| `valor_unitario_eur` | `NUMERIC(28,12)` | `NOT NULL` | Coste total / cantidad inicial |
| `estado` | `VARCHAR(16)` | `NOT NULL` | `ABIERTO`, `AGOTADO`, `BLOQUEADO` |

- **Índice:** `ix_tax_lots_fifo` sobre `(asset_id, fecha_adquisicion, id)`.
- **Regla:** el consumo de lotes se registra en `audit_log` y nunca modifica `operations`.

### 15. `tax_events`

Evento fiscal calculado para una transmisión o permuta, preparado para revisión profesional.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `operation_id` | `INTEGER` | `FK → operations.id`, `NOT NULL` | |
| `ejercicio` | `SMALLINT` | `NOT NULL` | Año de `fecha_entrega` |
| `tipo_evento` | `VARCHAR(24)` | `NOT NULL` | `GANANCIA`, `PERDIDA`, `PERMUTA`, `NO_SUJETA`, `PERDIDA_DIFERIDA` |
| `valor_transmision_eur` | `NUMERIC(20,2)` | `NOT NULL` | |
| `valor_adquisicion_eur` | `NUMERIC(20,2)` | `NOT NULL` | Suma de lotes consumidos |
| `gastos_eur` | `NUMERIC(20,2)` | `NOT NULL DEFAULT 0` | Adquisición y transmisión |
| `importe_ganancia_eur` | `NUMERIC(20,2)` | `NOT NULL DEFAULT 0` | |
| `importe_perdida_eur` | `NUMERIC(20,2)` | `NOT NULL DEFAULT 0` | |
| `criterio` | `VARCHAR(16)` | `NOT NULL DEFAULT 'FIFO'` | Manual AEAT Renta 2025, DGT V1149-18 y V1604-18 |
| `detalle_lotes` | `TEXT` | `NULL` | JSON con lotes consumidos y cantidades |
| `revisado_profesional` | `BOOLEAN` | `NOT NULL DEFAULT FALSE` | Estado de revisión humana |

- **Única:** `(operation_id, tipo_evento)`.
- **Índice:** `ix_tax_events_ejercicio` sobre `(ejercicio, tipo_evento)`.

### 16. `sync_history`

Registro de cada lectura de un origen externo (blockchain, importación FX), con su ventana de bloques o fechas.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `fuente` | `VARCHAR(40)` | `NOT NULL` | `BASE_RPC`, `POLYGON_RPC`, `FRANKFURTER` |
| `rpc_url_hash` | `CHAR(64)` | `NULL` | Hash del endpoint configurado, sin secretos |
| `bloque_desde` | `INTEGER` | `NULL` | |
| `bloque_hasta` | `INTEGER` | `NULL` | |
| `fecha_inicio` | `DATETIME` | `NOT NULL` | UTC |
| `fecha_fin` | `DATETIME` | `NULL` | UTC |
| `registros_nuevos` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `estado` | `VARCHAR(24)` | `NOT NULL` | `OK`, `PARCIAL`, `ERROR` |
| `mensaje_error` | `VARCHAR(500)` | `NULL` | Código saneado, sin claves ni datos personales |

- **Índice:** `ix_sync_history_fuente_fecha` sobre `(fuente, fecha_inicio)`.

### 17. `audit_log`

Registro de auditoría de solo inserción. No admite `UPDATE` ni `DELETE` desde la aplicación.

| Columna | Tipo | Restricción | Nota |
| --- | --- | --- | --- |
| `entidad_tipo` | `VARCHAR(40)` | `NOT NULL` | Nombre de tabla |
| `entidad_id` | `INTEGER` | `NOT NULL` | |
| `accion` | `VARCHAR(32)` | `NOT NULL` | `INSERT`, `RECTIFICAR`, `BLOQUEAR`, `EXPORTAR`, `BORRAR_CONFIRMADO` |
| `actor` | `VARCHAR(40)` | `NOT NULL DEFAULT 'titular'` | |
| `motivo` | `VARCHAR(255)` | `NULL` | |
| `antes_json` | `TEXT` | `NULL` | Sin secretos |
| `despues_json` | `TEXT` | `NULL` | Sin secretos |

- **Índice:** `ix_audit_log_entidad` sobre `(entidad_tipo, entidad_id, creado_en)`.

## Política de auditoría y conservación

1. **Inmutabilidad de originales.** `bank_transactions`, `cash_movements`, `blockchain_transactions`, `operations`, `import_batches`, `tax_lots`, `tax_events` y `audit_log` solo admiten `INSERT`. Una corrección crea una fila nueva con `operacion_rectifica_id` o un asiento compensatorio y deja constancia en `audit_log`; no se edita ni borra el registro original.
2. **Bloqueo frente a supresión.** Cuando el titular ejerza una supresión de datos personales, los datos se bloquean (`estado = BLOQUEADO`, sin tratamiento ni visualización) y se conservan mientras lo exija la obligación fiscal; pasado el plazo, se destruyen tras confirmación explícita. `audit_log` conserva el hecho del bloqueo y su fecha, sin incorporar el contenido sensible (LOPDGDD 32, orientativo).
3. **Ficheros originales.** Los extractos importados y los justificantes se conservan en local con hash registrado; nunca se sobrescriben. El borrado de un fichero requiere confirmación explícita y deja asiento en `audit_log`.
4. **Trazabilidad de lecturas externas.** Toda sincronización con RPC o FX deja una fila en `sync_history` con la ventana leída y el resultado, sin credenciales ni claves.
5. **Copias de seguridad.** El respaldo local incluye `data/app.db` y `private_documents/`; la restauración comprueba hashes de `audit_log` y `documents` antes de dar el contenido por válido.
