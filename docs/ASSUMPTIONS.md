# Supuestos y huecos

Este fichero recoge lo que el proyecto no responde y lo que se ha supuesto para redactar la documentación inicial. Los huecos detienen la implementación de la fase afectada hasta que el titular los resuelva o acepte la respuesta recomendada. Las dudas jurídicas que la guía orientativa no resuelve se enumeran al final como consultas legales, para revisión de un profesional cualificado.

## Supuestos adoptados para la documentación

| Id   | Supuesto                                                                                                                                                                                              | Base                                                                                                            | Efecto si cambia                                                                                       |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| S-01 | El titular es persona física con residencia fiscal en España y sin actividad económica vinculada a las operaciones con monedas virtuales.                                                             | Encargo: fiscalidad española y gestión personal de fiat euro / crypto assets.                                                       | De existir actividad económica, cambia el régimen fiscal y la fase 5.                                  |
| S-02 | El titular conserva la custodia de sus propias claves y no usa exchanges custodios para las posiciones on-chain que se registran.                                                                     | Encargo: Revolut + efectivo + Base/Polygon personales.                                                          | Si hay custodia de terceros, cambia el alcance de `wallets` y las obligaciones informativas a revisar. |
| S-03 | El uso principal son importes fiat en euros y criptoactivos, sin perjuicio de que el esquema admite otros activos y redes.                                                                             | Encargo: activos fiat euro / crypto assets personales.                                                           | Añadir activos y pares de cambio en `assets`, `tokens` y `exchange_rates` sin cambiar el esquema.      |
| S-04 | Precisión `Numeric(20,2)` para importes EUR, `Numeric(20,10)` para tipos de cambio y `ExactDecimal(64)` (texto decimal exacto) para cantidades de cualquier activo, incluidos tokens de 18 decimales. | `src/crypto_manager/models/entities.py`, `models/types.py` y migración `b7c4e91a2d05_generic_asset_amounts.py`. | Ajustar mediante una migración nueva antes de cargar datos reales.                                     |
| S-05 | Límite de 10 MB por justificante y formatos `.pdf`, `.jpg`, `.jpeg`, `.png`, `.csv`, `.xlsx`, `.txt`; cabecera mágica solo para PDF/JPEG/PNG.                                                         | Ajustes por defecto en `src/crypto_manager/config/settings.py` y validación en `documents/service.py`.          | Parámetro configurable en `.env` (`max_document_size_bytes`, `allowed_document_extensions`).           |
| S-06 | Plazo de conservación de los registros financieros originales ligado a la obligación fiscal, con bloqueo posterior previsto para la Fase 6.                                                           | `docs/ERD.md` y `docs/SECURITY.md`; revisión profesional pendiente.                                             | Ajustar la política de bloqueo y destrucción.                                                          |

## Huecos

### H-01 · Formato exacto de los extractos de Revolut España

- **Dato que falta:** Columnas, separador, codificación, formato de fecha e importe, y si el titular descarga CSV o XLSX (y si existe variante entre cuenta EUR y multidivisa).
- **Pregunta:** ¿Qué fichero exporta Revolut España y cómo se llaman sus columnas?
- **Respuesta recomendada:** Adjuntar un extracto de muestra con los campos ocultados para fijar el mapa de columnas en `src/crypto_manager/banking/revolut_statements.py`; mantener `CSV` y `XLSX` como formatos soportados.
- **Efecto:** Sin muestra no se puede cerrar el criterio de aceptación de la fase 3.

### H-02 · Activos y redes a sincronizar y bloque inicial

- **Dato que falta:** Qué criptoactivos y redes EVM tiene el titular (inicialmente USDC en Base, Polygon PoS o ambas), direcciones propias que deben sincronizarse y bloque o fecha desde el que existe actividad.
- **Pregunta:** ¿En qué cadenas y desde qué bloque o fecha se sincroniza cada dirección?
- **Respuesta recomendada:** Configurar ambas redes con las direcciones nativas de Circle verificadas y fijar `bloque_desde` en el primer bloque con actividad conocida o en el despliegue del token, con aviso de que los RPC públicos no garantizan historial de archivo completo.
- **Efecto:** Define `wallets`, `tokens`, `sync_history` y el coste de lectura de la fase 2.

### H-03 · Criterio de valoración EUR y existencia de actividad económica

- **Dato que falta:** Criterio de conversión a euros que usará el titular para cada operación (tipo del BCE de la fecha de entrega, valor real de la transacción o bien contravalor otro) y confirmación de que no hay actividad económica.
- **Pregunta:** ¿Qué valor en euros debe registrarse por operación y las operaciones se realizan al margen de cualquier actividad empresarial o profesional?
- **Respuesta recomendada:** Registrar el contravalor EUR real de cada transacción cuando exista; para permutas y operaciones sin contravalor directo usar el tipo de referencia del BCE de la fecha de entrega vía Frankfurter (`providers=ecb`), con opción manual y fuente auditada. Confirmar ausencia de actividad económica.
- **Efecto:** Determina `eur_amount`, `exchange_rates` y el régimen de la Fase 5.

### H-04 · Tratamiento de un mismo criptoactivo en varias cadenas como bien económico

- **Dato que falta:** Criterio fiscal del titular y de su asesor sobre si un mismo criptoactivo desplegado en dos cadenas (por ejemplo, USDC nativo en Base y en Polygon PoS) constituye el mismo bien homogéneo a efectos de FIFO y de la regla de permutas.
- **Pregunta:** ¿Se agrupan los saldos del criptoactivo de ambas cadenas en un único lote FIFO por activo o se tratan por separado?
- **Respuesta recomendada:** Modelar un único `asset` por criptoactivo con varios `tokens` (uno por cadena, ver `docs/ERD.md`) y aplicar FIFO global sobre `tax_lots` del activo, dejando explícita la decisión para revisión profesional antes de presentar cualquier declaración.
- **Efecto:** Cambia el cálculo previsto de lotes y los `tax_events` de permutas entre cadenas en la Fase 5.

### H-05 · Datos personales de contrapartes

- **Dato que falta:** Base jurídica y alcance de los datos de terceros que figuren en los extractos o justificantes (nombre, alias, NIF), y si se prevén menores de 14 años entre los interesados.
- **Pregunta:** ¿Se limitarán los datos de contrapartes a un alias propio del titular y sin NIF, y se confirma que no hay menores de 14 años?
- **Respuesta recomendada:** Guardar solo un alias elegido por el titular en `counterparties` y no almacenar NIF ni datos de menores; mínimo por defecto conforme a DP-01 y DP-09 (RGPD 5 y 25).
- **Efecto:** Afecta al esquema y a la información al interesado (RGPD 14), además de la consulta legal CL-01.

### H-06 · Token de acceso (resuelto)

- **Estado:** Resuelto. El token de acceso está configurado en `.env`, fuera del control de versiones.
- **Seguimiento:** mantener el token fuera del repositorio y rotarlo si se expone.

### H-07 · Exclusión de `data/`, `.env` y cuadernos del control de versiones (resuelto en el árbol actual)

- **Estado:** Resuelto. El `.gitignore` presente excluye `.env`, `data/`, `private_documents/`, `backups/` y `.ipynb_checkpoints/`.
- **Pregunta pendiente:** Confirmar que se mantendrá esta exclusión y que ningún ajuste futuro incluirá `.env` o `private_documents/` en el repositorio.
- **Respuesta recomendada:** Mantener las entradas y comprobarlas en cada fase antes de introducir datos reales.

## Consultas legales

Estas dudas no las resuelve la guía orientativa `data-protection-guideline` ni los artículos empaquetados. Requieren respuesta de un profesional cualificado; hasta entonces no se codifica una regla automática sobre ellas.

- **CL-01 · Datos personales de contrapartes en extractos propios.**
  - _Pregunta:_ ¿Cuál es la base jurídica (RGPD 6) y el alcance de la obligación de información (RGPD 14) cuando el titular registra en su gestor local los alias o nombres de terceros que aparecen en sus propios extractos bancarios y justificantes?
  - _Contexto:_ `counterparties`, `bank_transactions.description`, `bank_transactions.counterparty_name` y `documents` pueden contener datos de terceros sin relación contractual con el proyecto.
  - _Artículos candidatos:_ RGPD 6.1.f (interés legítimo), RGPD 14, RGPD 5.1.c (minimización), LOPDGDD 11.

- **CL-02 · Regla anti-recompra del art. 33.5.e LIRPF aplicada a monedas virtuales.**
  - _Pregunta:_ ¿Debe aplicarse la regla de no cómputo de pérdidas por readquisición del mismo elemento dentro del año siguiente (art. 33.5.e LIRPF) a ventas de criptoactivos con pérdida seguidas de recompra?
  - _Contexto:_ La DGT no ha declarado expresamente esta regla para criptoactivos; el Manual Práctico IRPF 2025 de la AEAT la describe para «otros elementos patrimoniales» con un plazo de un año posterior y exige que se adquiera el mismo elemento patrimonial transmitido. Dado que la AEAT califica las monedas virtuales como bienes inmateriales, existe duda sobre su aplicación y sobre si un mismo criptoactivo en dos cadenas constituye «el mismo elemento».
  - _Artículos candidatos:_ Ley 35/2006 arts. 33.5.e y 34; Manual Práctico IRPF 2025, «Pérdidas patrimoniales que no se computan fiscalmente como tales» y «Concepto»; DGT V1149-18, V1604-18 y V1662-23; H-04.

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
