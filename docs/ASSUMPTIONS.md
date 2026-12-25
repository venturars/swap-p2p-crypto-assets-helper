# Consultas legales y fuentes oficiales

Este fichero recoge las dudas jurídicas que la guía orientativa no resuelve y las fuentes oficiales verificadas. Requieren respuesta de un profesional cualificado; hasta entonces no se codifica una regla automática sobre ellas.

## Consultas legales

- **CL-01 · Datos personales de contrapartes en extractos propios.**
  - _Pregunta:_ ¿Cuál es la base jurídica (RGPD 6) y el alcance de la obligación de información (RGPD 14) cuando el titular registra en su gestor local los alias o nombres de terceros que aparecen en sus propios extractos bancarios y justificantes?
  - _Contexto:_ `counterparties`, `bank_transactions.description`, `bank_transactions.counterparty_name` y `documents` pueden contener datos de terceros sin relación contractual con el proyecto.
  - _Artículos candidatos:_ RGPD 6.1.f (interés legítimo), RGPD 14, RGPD 5.1.c (minimización), LOPDGDD 11.

- **CL-02 · Regla anti-recompra del art. 33.5.e LIRPF aplicada a monedas virtuales.**
  - _Pregunta:_ ¿Debe aplicarse la regla de no cómputo de pérdidas por readquisición del mismo elemento dentro del año siguiente (art. 33.5.e LIRPF) a ventas de criptoactivos con pérdida seguidas de recompra?
  - _Contexto:_ La DGT no ha declarado expresamente esta regla para criptoactivos; el Manual Práctico IRPF 2025 de la AEAT la describe para «otros elementos patrimoniales» con un plazo de un año posterior y exige que se adquiera el mismo elemento patrimonial transmitido. Dado que la AEAT califica las monedas virtuales como bienes inmateriales, existe duda sobre su aplicación y sobre si un mismo criptoactivo en dos cadenas constituye «el mismo elemento».
  - _Artículos candidatos:_ Ley 35/2006 arts. 33.5.e y 34; Manual Práctico IRPF 2025, «Pérdidas patrimoniales que no se computan fiscalmente como tales» y «Concepto»; DGT V1149-18, V1604-18 y V1662-23.

- **CL-03 · Obligaciones informativas 172, 173 y 721 para autocustodia personal.**
  - _Pregunta:_ ¿Está el titular, como persona física sin actividad económica y con custodia propia de claves, obligado a presentar alguno de los modelos 172, 173 o 721, o corresponden exclusivamente a entidades informadoras y a tenencia en el extranjero en los términos regulados?
  - _Contexto:_ El encargo pide revisar estos modelos. La Orden HFP/887/2023 y las FAQ de la AEAT delimitan los modelos 172 y 173 a entidades que prestan servicios de custodia de claves o cambio por cuenta de terceros; el modelo 721 se aprobó al amparo de la Ley 11/2021 para monedas virtuales situadas en el extranjero y su alcance para autocustodia requiere confirmación profesional. La aplicación no genera ni presenta ninguno de estos modelos.
  - _Artículos y normas candidatas:_ Ley 11/2021 (modelo 721); Orden HFP/887/2023 (modelos 172 y 173); artículos 39 bis y 39 ter del RGAT; Orden HFP/886/2023; DGT V1662-23 y V2616-22.

## Fuentes oficiales verificadas

**Fiscalidad española**

- Ley 35/2006, de 28 de noviembre (BOE-A-2006-20764), arts. 33 y 34: <https://www.boe.es/buscar/doc.php?id=BOE-A-2006-20764>.
- AEAT, Manual Práctico IRPF 2025, «Concepto» (bienes inmateriales): <https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/irpf-2025/c11-ganancias-perdidas-patrimoniales/monedas-virtuales/concepto.html>.
- AEAT, Manual Práctico IRPF 2025, «Compra y venta de monedas virtuales: tributación en el IRPF del inversor» (FIFO, gastos, imputación por entrega): <https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/irpf-2025/c11-ganancias-perdidas-patrimoniales/monedas-virtuales/compra-venta-monedas-virtuales-tributacion-inversor.html>.
- AEAT, Manual Práctico IRPF 2025, «Pérdidas patrimoniales que no se computan fiscalmente como tales» (art. 33.5): <https://sede.agenciatributaria.gob.es/Sede/ayuda/manuales-videos-folletos/manuales-practicos/irpf-2025/c11-ganancias-perdidas-patrimoniales/ganancias-perdidas-patrimoniales-que-no-bi/perdidas-patrimoniales-que-no-se-tales.html>.
- AEAT, Asistente Informador Renta 2025, id 9.2.2 (FIFO, gastos, período impositivo de la entrega): <https://www2.agenciatributaria.gob.es/wlpl/AVAC-CALC/InformadorRenta2025?id=9.2.2>.
- DGT, consultas vinculantes V1149-18 y V1604-18 (FIFO): <https://petete.tributos.hacienda.gob.es/consultas/?num_consulta=V1149-18>, <https://petete.tributos.hacienda.gob.es/consultas/?num_consulta=V1604-18>.
- DGT, consulta vinculante V1662-23 (permutas y localización de claves): <https://petete.tributos.hacienda.gob.es/consultas?num_consulta=V1662-23>.
- Orden HFP/887/2023, de 26 de julio (BOE-A-2023-17430), modelos 172 y 173: <https://www.boe.es/buscar/doc.php?id=BOE-A-2023-17430>.
- Ley 11/2021, de 9 de julio (modelo 721) y FAQ de la AEAT sobre modelos 172 y 173: <https://sede.agenciatributaria.gob.es/Sede/procedimientoini/GI55.shtml>, <https://sede.agenciatributaria.gob.es/Sede/normativa-criterios-interpretativos/analisis/Obligaciones_informativas_nacionales_e_internacionales_y_sus_modelos.html>.

**Integraciones técnicas**

- Revolut Open Banking, acceso TPP y límites: <https://developer.revolut.com/docs/guides/build-banking-apps/introduction-to-the-open-banking-api/who-can-access-the-api>, <https://developer.revolut.com/docs/guides/build-banking-apps/usage-and-limits>.
- Base, conexión y RPC: <https://docs.base.org/get-started/connect-to-base>, <https://docs.base.org/base-chain/api-reference/rpc-overview>.
- Polygon PoS, endpoints RPC y retirada de endpoints propios: <https://docs.polygon.technology/pos/reference/rpc-endpoints>, <https://forum.polygon.technology/t/deprecation-of-polygons-public-rpc-endpoints-mainnet-amoy/22014>.
- Circle, direcciones de USDC nativo: <https://developers.circle.com/stablecoins/usdc-contract-addresses>.
- Frankfurter, documentación, proveedor BCE y licencia: <https://frankfurter.dev/docs>, <https://frankfurter.dev/providers/ecb>, <https://frankfurter.dev/license>.
