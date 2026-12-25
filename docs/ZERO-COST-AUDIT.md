# Auditoría de coste recurrente €0

Coste recurrente: **€0/mes**. Ninguna dependencia ni integración de la aplicación requiere suscripción, cuenta de usuario, API key de pago ni servicio hosted. La tabla siguiente cubre todas las dependencias de `docs/DEPENDENCIES.md` y todos los accesos externos previstos.

## Dependencias locales

| Elemento | Open source | Cuenta requerida | API key requerida | Límite gratuito | Pago requerido | ¿Deja de funcionar sin suscripción? |
| --- | --- | --- | --- | --- | --- | --- |
| Python 3.12+ | Sí (PSF) | No | No | Sin límite de uso local | No | No |
| SQLAlchemy 2.x | Sí (MIT) | No | No | Sin límite | No | No |
| Alembic | Sí (MIT) | No | No | Sin límite | No | No |
| Pandas | Sí (BSD-3-Clause) | No | No | Sin límite | No | No |
| Web3.py | Sí (MIT) | No | No | Sin límite de la biblioteca | No | No |
| Pydantic | Sí (MIT) | No | No | Sin límite | No | No |
| pydantic-settings | Sí (MIT) | No | No | Sin límite | No | No |
| python-dotenv | Sí (MIT) | No | No | Sin límite | No | No |
| JupyterLab | Sí (BSD-3-Clause) | No | No | Sin límite | No | No |
| ipywidgets | Sí (BSD-3-Clause) | No | No | Sin límite | No | No |
| ipykernel | Sí (BSD-3-Clause) | No | No | Sin límite | No | No |
| requests | Sí (Apache-2.0) | No | No | Sin límite | No | No |
| tzdata | Sí (Python-2.0) | No | No | Sin límite | No | No |
| Pytest | Sí (MIT) | No | No | Sin límite | No | No |
| openpyxl | Sí (MIT) | No | No | Sin límite | No | No |
| import-linter | Sí (MIT) | No | No | Sin límite | No | No |
| uv | Sí (Apache-2.0 OR MIT) | No | No | Sin límite | No | No |
| SQLite (incluido en Python) | Sí (dominio público) | No | No | Sin límite de tamaño práctico local | No | No |
| Almacenamiento local `data/` | No aplica (disco del equipo) | No | No | Capacidad del disco del titular | No | No |

## Integraciones externas

| Integración | Open source | Cuenta requerida | API key requerida | Límite gratuito | Pago requerido | ¿Deja de funcionar sin suscripción? |
| --- | --- | --- | --- | --- | --- | --- |
| Revolut España (importación CSV/XLSX) | No aplica (exportación del usuario) | Cuenta bancaria propia ya existente | No | Exportación de extractos incluida en la cuenta personal | No (para importar en la app) | No: la importación manual no depende de ningún servicio de terceros |
| Base Mainnet RPC `https://mainnet.base.org` | No aplica (infraestructura pública) | No | No | Público, gratuito, con limitación de tasa y *best effort* | No | No hay suscripción; el endpoint público puede fallar, limitar o retirar namespaces |
| Polygon PoS RPC `https://polygon.drpc.org` | Proveedor listado en docs oficiales | No | No | Público, gratuito, con posibles límites de tasa o tráfico | No | No hay suscripción; el proveedor público puede cambiar sus condiciones |
| Frankfurter `https://api.frankfurter.dev/v2/rate/usd/eur?providers=ecb` | Sí (MIT) | No | No | Sin cuotas mensuales ni diarias; solo limitación de tasa anti-abuso; autoalojable con Docker | No | No; está previsto para la fase 5 y hoy no se consulta ni se cachea |
| BCE a través de Frankfurter (`providers=ecb`) | Datos públicos del BCE | No | No | Consulta de tipos de referencia publicados por el BCE | No | No |

## Hallazgos verificados

### Revolut Open Banking: no aplicable a uso personal sin licencia

La documentación oficial de Revolut restringe el acceso a la Open Banking API a **Third Party Providers (TPP) regulados bajo PSD2** (AISP o PISP en la UE o Reino Unido), que deben registrar su aplicación con un certificado **eIDAS** u **OBIE** válido. No hace falta contrato con Revolut para un TPP autorizado, pero sí la condición de TPP regulado: <https://developer.revolut.com/docs/guides/build-banking-apps/introduction-to-the-open-banking-api/who-can-access-the-api>.

Los límites documentados son: como máximo **4 peticiones de información de cuenta en 24 horas por cuenta, endpoint y consentimiento** en el régimen AISP, y acceso a transacciones de más de **90 días solo durante los primeros 5 minutos tras autorizar el consentimiento (SCA)**; pasado ese plazo solo se devuelven los últimos 90 días: <https://developer.revolut.com/docs/guides/build-banking-apps/usage-and-limits>.

No existe una solución gratuita y legalmente conforme verificada para conectar una cuenta **Revolut Personal España** a una aplicación propia sin licencia de TPP. Servicios intermedios como `open-banking.io` ofrecen acceso sin certificados a Revolut Personal a **3 €/mes por la primera cuenta y 1 €/mes por cada cuenta adicional**, con IVA incluido (<https://open-banking.io/en/how-billing-works>, <https://open-banking.io/en/banks/es-revolut>): **no se usan**, porque rompen el coste €0/mes y añaden un tercero al tratamiento de datos.

**Alternativa elegida:** importación manual de extractos CSV/XLSX exportados desde Revolut, sin credenciales bancarias y con conservación del fichero original y hash en `import_batches`.

### Base Mainnet

- Chain ID **8453**, RPC público `https://mainnet.base.org`, documentado como gratuito, con limitación de tasa y *best effort*, no adecuado para aplicaciones de producción: <https://docs.base.org/get-started/connect-to-base>.
- **HTTP only**: el RPC público no sirve WebSocket (`eth_subscribe`, `newHeads`, `logs`) ni los namespaces `debug`, `trace` o `txpool`; Base retiró esos namespaces y redujo el límite de lectura el 8 de octubre de 2026: <https://docs.base.org/base-chain/api-reference/rpc-overview>.
- USDC nativo de Circle en Base: `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913` (<https://developers.circle.com/stablecoins/usdc-contract-addresses>). No confundir con USDbC (`0xd9aAEc86B65D86f6A7B5B1b0c42FFA531710b6CA`), que es un token puente.

### Polygon PoS

- Chain ID **137**, la documentación oficial lista `https://polygon.drpc.org` como endpoint principal y varios proveedores públicos sin clave (Tenderly, Allnodes, Nodies, 1RPC, OnFinality, entre otros): <https://docs.polygon.technology/pos/reference/rpc-endpoints>. Los RPC públicos son gratuitos pero pueden aplicar límites de tasa o tráfico.
- Polygon retiró sus endpoints públicos operados por la fundación (`https://polygon-rpc.com`, `https://rpc-mainnet.polygon.technology` y el de Amoy) el **31 de julio de 2026** para Mainnet y el 17 de julio para Amoy: <https://forum.polygon.technology/t/deprecation-of-polygons-public-rpc-endpoints-mainnet-amoy/22014>. El proyecto **no usa** `polygon-rpc.com`.
- USDC nativo de Circle en Polygon PoS: `0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359` (<https://developers.circle.com/stablecoins/usdc-contract-addresses>).

### FX histórico

- Frankfurter es open source bajo licencia MIT, no pide clave ni cuenta, ofrece tipos de referencia diarios de bancos centrales y datos históricos, permite el autohospedaje y no establece cuotas mensuales: <https://frankfurter.dev/docs>, <https://frankfurter.dev/providers/ecb>, <https://frankfurter.dev/license>.
- Endpoint verificado con `providers=ecb`: `https://api.frankfurter.dev/v2/rate/usd/eur?providers=ecb`.
- Aviso de la propia fuente: para trabajo fiscal o contable se debe contrastar la cifra con la publicación oficial del proveedor, y la API pública no ofrece SLA (<https://frankfurter.dev/license>). La consulta, el guardado del tipo y su fuente en `exchange_rates`, y la introducción manual están **previstos para la Fase 5**; hoy `exchange_rates` existe solo como tabla del esquema y la app funciona sin red.

## Aviso sobre disponibilidad y alternativas gratuitas

Los RPC públicos **no garantizan disponibilidad, SLA ni historial de bloques ilimitado**: pueden aplicar límites de tasa, restringir namespaces o dejar de responder sin previo aviso, como muestra la retirada de `polygon-rpc.com`. El historial on-chain disponible depende de si el nodo es archivo o poda datos antiguos.

Para mantener el coste en €0/mes, la configuración permite sustituir el endpoint por:

1. Otro RPC público sin clave de los listados en la documentación oficial de cada red (por ejemplo `https://polygon.publicnode.com` o `https://polygon.drpc.org` en Polygon).
2. Un nodo propio local (por ejemplo un cliente Ethereum/Polygon o un nodo Base en el equipo del titular), sin coste de suscripción y con control del historial.

Diseño previsto para la Fase 2: la sincronización guardará el bloque último completado en `sync_history` y en `checkpoint`, de modo que un fallo del RPC no obligue a pagar un proveedor y se pueda reanudar al cambiar de endpoint. En Fase 1 `sync_history` existe en el esquema pero todavía no se escribe: `SYNC_ON_STARTUP` está reservado para esas futuras sincronizaciones.

## Resumen

| Concepto | Coste recurrente |
| --- | --- |
| Dependencias Python y herramientas | €0 |
| Almacenamiento SQLite y documentos en disco local | €0 |
| Revolut (importación manual CSV/XLSX) | €0 adicional |
| RPC Base y Polygon públicos | €0 |
| FX histórico (Frankfurter o introducción manual) | €0 |
| Servicios de pago, SaaS, hosted DB o cloud | No contratados |
| **Total** | **€0/mes** |

Costes puntuales ajenos a la aplicación (electricidad, disco, conexión a internet o la propia cuenta bancaria del titular) no se incluyen en el coste recurrente de software.
