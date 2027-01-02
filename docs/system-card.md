<!-- setup-compliance sha256=0cdd127f269b85e4395052f9100d8edd1290a2f1acbcb6cc6bb737f8d008a56f -->
<!-- setup-compliance sha256=43e76b0bdd7662f80f6b32ca77f3302e1b11f044e2f145b07c028a0da9b8ea1d -->
# System card

Fecha: 2027-01-01.

## Descripción del sistema

Aplicación local-first de gestión de activos fiat euro y criptoactivos personales, justificantes y fiscalidad orientativa del IRPF español. Está formada por una base SQLite (`data/app.db`) con 24 tablas ORM con `Decimal`, migraciones Alembic, servicios de operaciones, efectivo, documentos, contrapartes, enlaces entre movimientos, valoración, respaldos y exportación CSV/XLSX, integraciones aisladas de solo lectura (Enable Banking AIS para Revolut y Web3.py para consultas on-chain) y una interfaz JupyterLab con ipywidgets formada por los cuadernos de `src/crypto_manager/ui/` (explorador de carteras, registro de carteras, catálogo de redes y tokens, explorador bancario y de efectivo, el cuaderno de cuentas con saldos, enlaces y resultado por periodo, y el centro de transferencias con calculadora orientativa que muestra la fuente del tipo aplicado y secciones explicativas de envío bancario y de wallet con listados de solo lectura), sin tablero único. El arranque (`src/crypto_manager/ui/launcher.py`) sirve solo en `127.0.0.1` con token de `.env`, sin servidor ni cuentas de usuario. El retorno de la autorización AIS llega a un listener HTTPS de loopback (`127.0.0.1`) abierto solo durante la autorización, sin servidor externo. No incluye modelos de IA propios ni de terceros y el coste recurrente es €0/mes.

Fuente: README.md; docs/CONSTITUTION.md, secciones «Objetivo», «Alcance» y «Principios»; docs/ARCHITECTURE.md; docs/SECURITY.md; docs/status.md; entrevista (2026-12-25)

> **Hueco:** el cálculo fiscal y parte de la conciliación automática están pendientes. El hardening RGPD y de respaldos descrito está cerrado. La descripción refleja el estado actual documentado en `docs/status.md`.

## Uso previsto y fuera de uso

- **Uso previsto:** registro, consulta y corrección auditada de operaciones y movimientos de efectivo; almacenamiento privado local de justificantes con SHA-256; sincronización AIS de solo lectura; exportación y copias de seguridad locales verificadas; preparación de información fiscal para revisión de un profesional cualificado.
- **Usuarios:** únicamente el titular persona física, en su propio equipo y en ámbito estrictamente personal y doméstico.
- **Fuera de uso:** acceso automatizado a cuentas bancarias con credenciales, Open Banking con credenciales propias o scraping, envío de transacciones o firma de mensajes, custodia de claves privadas, presentación de declaraciones o modelos informativos (172, 173, 721), asesoramiento fiscal vinculante, servicios de pago, almacenamiento cloud, envío de datos a IA externa y uso por terceros o menores de 14 años.

Fuente: docs/CONSTITUTION.md, secciones «Objetivo», «Alcance» y «Datos personales»; docs/SECURITY.md; entrevista (2026-12-25)

## Modelos y datos

No hay modelos propios ni de terceros, pesos de modelo ni datos de entrenamiento; por eso no se generan `model-card.md` ni `data-card.md`. Los datos proceden de registros manuales del titular, justificantes locales, contrapartes como alias sin NIF, notas de texto local de los enlaces, con validación de NIF, DNI, NIE e IBAN español (no sustituye la responsabilidad del titular de no escribir otros datos identificativos), direcciones públicas propias en Base y Polygon PoS, tipos EUR/USD de Frankfurter/BCE cacheados, precios cripto de CoinGecko público (sin clave) para el cálculo orientativo del centro de transferencias y lectura AIS de solo lectura de Revolut mediante Enable Banking. Todo permanece en el equipo salvo las consultas de solo lectura a RPC, a la API de tipos de cambio y a CoinGecko, que solo recibe el identificador del activo y la divisa de cotización, sin envío de datos personales a la API ni a IA externa ni a la nube.

Fuente: README.md; docs/CONSTITUTION.md, sección «Alcance» y «Principios»; docs/SECURITY.md; detect de setup-compliance (2026-12-25), `aiSignals: []`, `datasetFiles: []`; entrevista (2026-12-25)

Los extremos RPC se guardan en `catalog_networks` (`https://mainnet.base.org` para Base y `https://polygon.drpc.org` para Polygon PoS en la siembra) y se editan en el cuaderno de catálogo. La prueba de RPC es una lectura única de `eth_chainId` que pulsa la persona, sin escritura en la base. En el entorno local se usan nodos propios de Tenderly con clave de acceso: la URL se enmascara en la tabla y los avisos del cuaderno y se sustituye por `<endpoint>` en errores, pero queda guardada en `data/app.db` y en sus respaldos. Cada consulta de solo lectura envía al proveedor la dirección de la cartera, los rangos de bloques, la IP de origen y las cabeceras HTTP. El uso es exclusivamente personal y doméstico, sin contrato de encargo ni valoración de transferencias internacionales; un nodo propio o local se recomienda por minimización, no se exige. El botón «Sincronizar cartera» del explorador usa esos mismos extremos para la cartera seleccionada. El enlace del hash de cada transacción abre, solo cuando la persona lo pulsa, el explorador público de su red, tomado del catálogo (`basescan.org` o `polygonscan.com`). Al pulsarlo, el navegador envía el hash y, como en cualquier petición web, la IP y las cabeceras HTTP a ese sitio; la aplicación no recoge ni registra la IP ni las cabeceras, y no hay envío automático. El destinatario se declara solo por dominio y red, y esta navegación queda fuera de la excepción de destinatario RPC.

> **Hueco:** la política de retención de las respuestas de Enable Banking y de Frankfurter más allá del caché local en `exchange_rates` no está documentada.

## Evaluación

La verificación actual se apoya en Pytest, Ruff (linter y formateador), `import-linter` con dos contratos de fronteras en verde y `alembic check`, además de la comprobación de hashes SHA-256 en documentos y respaldos y la validación de permisos y rutas. La supervisión humana se ejerce en la confirmación manual de borrados, restauraciones y conciliaciones, y en la revisión profesional de la información fiscal. El proyecto declara y activa un registro local de trazas del ciclo de entrega con Phoenix: `PHOENIX_COLLECTOR_ENDPOINT=http://127.0.0.1:6006` en `.env`, plugin `.opencode/plugins/delivery-workflow-phoenix`, trazas y cola en `.phoenix/` y retención documentada de 30 días sin purga automática. Phoenix no arranca con `apply` y corre sin autenticación y solo desde `127.0.0.1`; entre sus límites conocidos están la licencia Elastic 2.0 y la descarga de `arize-phoenix==23.0.0` desde PyPI en la primera ejecución de `/start-phoenix`. Esta descripción es un dato a revisar, no una afirmación de conformidad.

Fuente: README.md, «Comprobaciones»; docs/status.md; docs/SECURITY.md; .env; .opencode/plugins/delivery-workflow-phoenix; detect de setup-compliance (2026-12-25), `traceMonitoring.declared: true`, `active: true`, `source: .env`, `retentionDays: 30`; entrevista (2026-12-25)

> **Hueco:** revisar qué fragmentos del proyecto entran en los spans y cómo se purgan las trazas tras los 30 días documentados, sin afirmar conformidad legal.

## Limitaciones y riesgos

La aplicación no calcula impuestos ni presenta declaraciones y no sustituye al asesor cualificado; la fiscalidad del proyecto se apoya en decisiones orientativas documentadas en `docs/status.md`. Entre las limitaciones técnicas abiertas están la redacción de importes y rutas absolutas en logs, la ausencia de plazo automático de conservación para las tablas distintas de carteras, efectivo y enlaces (cualquier fila personal puede bloquearse: `wallets` y `audit_log` con su columna `blocked_until` propia y el resto mediante `retention_blocks`) y la ausencia de detección de reorganizaciones en la sincronización on-chain. El bloqueo y la purga RGPD, la exportación auditada, el cifrado AES-256-GCM de copias y `PRAGMA integrity_check` en restauración ya están implementados. El bloque inicial de cada red se resuelve desde `catalog_networks.sync_start_date` (vacía = bloque 0) y puede rebobinarse por red con `WalletService.reset_chain_sync` para importar el historial completo (decisión cerrada en `docs/status.md`). No toma decisiones automatizadas sobre personas ni hace perfilado. En el entorno de desarrollo se usan agentes con modelos remotos (`opencode-go`, con base de transferencia `clausulas` declarada), por lo que debe revisarse que las sesiones no reciban datos personales del proyecto, conforme a la prohibición de `docs/SECURITY.md`. Ver `ai-act.md`, `dpia.md` y `SECURITY.md` para la clasificación propuesta, los riesgos de protección de datos y las amenazas de seguridad.

Fuente: docs/CONSTITUTION.md, sección «Principios»; docs/SECURITY.md; docs/status.md; opencode.json; entrevista (2026-12-25)

> **Hueco:** fijar la política de conservación del resto de tablas, completar la redacción de importes y rutas en logs y revisar la exposición de datos en las sesiones de desarrollo con modelos remotos. Los documentos de compliance son una base orientativa que la persona debe revisar y no certifican cumplimiento.

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.
