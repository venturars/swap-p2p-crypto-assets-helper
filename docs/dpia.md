<!-- setup-compliance sha256=80aa3e414342a2cde09e2cb290e1ae0ad2bca4dd9448871c22328fe41e0dd56f -->
# Evaluación de impacto en la protección de datos (DPIA)

Reglamento (UE) 2016/679, art. 35. Fecha: 2026-12-25.

## Datos del proyecto

- **Rol en el tratamiento:** responsable (el titular persona física decide la finalidad y los medios del tratamiento local).
- **Interesados:** el titular del proyecto y las contrapartes que aparezcan en sus operaciones personales y justificantes. No se prevén menores de 14 años.
- **Categorías especiales:** no. No se recogen datos de salud, origen étnico o racial, opiniones políticas, convicciones religiosas o filosóficas, afiliación sindical, datos genéticos o biométricos, vida u orientación sexual.
- **Estado de la DPIA:** no necesaria en principio para el alcance local y personal, sin perfilado, predicción ni tratamiento a gran escala.

Fuente: docs/CONSTITUTION.md, sección «Datos personales»

> **Hueco:** la valoración de que la DPIA no es necesaria es orientativa y no sustituye la decisión de la persona responsable si cambian el alcance o las fuentes de datos.

## 1. Descripción del tratamiento y sus fines

La aplicación trata en el equipo del titular datos de operaciones y movimientos de efectivo, justificantes (`.pdf`, imágenes, `.csv`, `.xlsx`, `.txt`), metadatos de documentos con SHA-256, alias de contrapartes sin NIF en las operaciones, enlaces entre operaciones de banco, efectivo y carteras propias (fechas, importes completos, valoración en EUR y una nota de texto local que rechaza NIF, DNI, NIE e IBAN español; la responsabilidad de no escribir otros datos identificativos es del titular), últimos cuatro dígitos de IBAN, alias de cartera y direcciones públicas propias de Base y Polygon PoS, con sus redes y tokens seguidos (que entran en el equipo del titular sin envío nuevo) y los eventos de transferencia de esas carteras, con las direcciones de contraparte on-chain (`from_address` y `to_address` de los eventos `Transfer`). Las direcciones de contraparte permanecen en local y no entran en exportaciones ni informes (decisión registrada en `docs/status.md`). La finalidad es la gestión patrimonial local, la conservación de justificantes y la preparación de información fiscal orientativa del IRPF español para revisión de un profesional cualificado. No hay servidor ni cuentas de usuario; la base SQLite (`data/app.db`), los justificantes (`private_documents/`) y los respaldos (`backups/`) permanecen en local. La sincronización on-chain de solo lectura está implementada desde la Fase 2 y consulta el RPC de cada red del catálogo (`https://mainnet.base.org` para Base y `https://polygon.drpc.org` para Polygon PoS en la siembra; en local, nodos propios de Tenderly con clave guardados en `catalog_networks`), al que envía la dirección pública de la cartera, los rangos de bloques, la IP de origen y las cabeceras HTTP. El uso es exclusivamente personal y doméstico (RGPD 2.2.c), sin contrato de encargo ni valoración de proveedores o transferencias internacionales; un nodo propio o local se recomienda por minimización (RGPD 25 y 32), no se exige. La URL con clave vive en `data/app.db` local, se enmascara en la UI y no se registra en errores (ver `docs/SECURITY.md`); la lectura bancaria AIS de Revolut (Enable Banking) está en curso; el mecanismo de bloqueo y purga está previsto para la Fase 6; el plazo prudencial de efectivo figura en el hueco de conservación.

Fuente: docs/CONSTITUTION.md, secciones «Objetivo» y «Alcance»; docs/SECURITY.md, «Arranque y superficie de red», «Almacenamiento y permisos» y «Corrección, borrado y auditoría»; README.md, «Lectura autónoma de Revolut»; docs/status.md

> **Hueco:** plazo concreto de conservación del resto de datos y destino final de las copias de seguridad y de los `raw_payload` al cerrar el ciclo de vida (previstos para Fase 6). Para movimientos de efectivo y su auditoría hay un criterio prudencial de seis años desde cada evento, hasta el 31 de diciembre del sexto año natural posterior; para los enlaces de transferencia y su nota, el mismo criterio desde la última fecha de sus dos movimientos enlazados (CL-11); su bloqueo y purga están previstos para la Fase 6. Los enlaces de transferencia (`transfer_links` y `transfer_link_legs`) tienen el plazo de seis años descrito antes; el bloqueo y la purga efectivos quedan para la Fase 6, igual que para carteras y efectivo, y hasta entonces no hay bloqueo implementado.

## 2. Necesidad y proporcionalidad

Base jurídica declarada: consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal (RGPD 6.1.a y RGPD 2.2.c), valoración orientativa no certificada. Para las carteras propias, la base es el uso exclusivamente personal (RGPD 2.2.c), que sustituye al consentimiento; la consulta de lectura al RPC se describe en `docs/SECURITY.md`. Los datos de contrapartes se limitan a un alias elegido por el titular y sin NIF, con exclusión doméstica documentada en `docs/status.md` y su revisión orientativa en el mismo registro; los datos de contrapartes no entran en exportaciones ni informes y, si el tratamiento de datos de terceros dejara de acogerse a la exclusión del art. 2.2.c, habría que documentar una base jurídica específica y la información al interesado. La minimización se aplica mediante alias sin identificadores, `iban_last4` sin IBAN completo y permisos restrictivos por defecto (`0700`/`0600`).

Fuentes de la decisión sobre datos de contrapartes (orientativa, no certificación): EUR-Lex CELEX 32016R0679, CELEX 62017CJ0025 y el checklist de `data-protection-guideline` v0.1.0. Límite: la guía empaqueta el texto de los artículos 6 y 14 (incluido 14.5); el de 2.2.c está en EUR-Lex (CELEX 32016R0679), y el de 4.1 se cita sin texto oficial. La conclusión sobre 2.2.c es CL-09 de docs/status.md.

Fuente: docs/CONSTITUTION.md, sección «Datos personales» y «Principios»; docs/SECURITY.md, «Secretos, logs y cuadernos» y «Protección de datos: criterio orientativo»; docs/status.md, decisiones sobre datos de contrapartes

> **Hueco:** si el tratamiento de datos de terceros dejara de acogerse a la exclusión del art. 2.2.c, habría que documentar una base jurídica específica y la información al interesado.
>
> **Estado:** el caso actual queda cubierto por CL-09 de docs/status.md, mientras se mantengan sus condiciones. El caso alternativo sigue abierto.

## 3. Riesgos para los derechos de los interesados

| Riesgo | Probabilidad | Gravedad | Ítem y artículo |
| --- | --- | --- | --- |
| Acceso local no autorizado a justificantes, operaciones o respaldos por permisos laxos o exposición del servidor | Baja | Alta | RGPD 25; RGPD 32; LOPDGDD 5 |
| Incorporación de NIF, IBAN completo u otros datos identificativos de contrapartes | Media | Media | RGPD 5; RGPD 25 |
| Nota de enlace con datos identificativos de terceros pese a la validación (la validación cubre NIF, DNI, NIE e IBAN, no todo dato identificativo) | Media | Baja | RGPD 5; RGPD 25 |
| Fuga de credenciales o claves en registros, excepciones o cuadernos | Media | Alta | RGPD 32; LOPDGDD 5 |
| Pérdida o corrupción de la base local y de los documentos | Baja | Alta | RGPD 32 |
| Copias activas o ausencia de bloqueo al corregir o borrar datos personales | Media | Media | RGPD 15 a 21; LOPDGDD 32 |
| Combinación de fuentes propias (banca AIS, efectivo, on-chain y justificantes) en un mismo enlace sin perfilado ni cesiones | Baja | Baja | RGPD 35 |
| Envío al RPC de la dirección de la cartera, los rangos de bloques, la IP de origen y las cabeceras HTTP en cada `eth_getLogs` y en la prueba de RPC (`eth_chainId`) que pulsa la persona en el cuaderno de catálogo | Media | Baja | Minimización, URL con clave en `catalog_networks` enmascarada en la UI y nodo propio recomendado (RGPD 25 y 32) |
| Envío de fragmentos del proyecto o datos personales a servicios o herramientas de IA externas | Media | Alta | RGPD 28; LOPDGDD 28; RGPD 32 |
| Registro local de trazas del ciclo de entrega con fragmentos del proyecto o datos personales en los spans | Baja | Media | RGPD 32; LOPDGDD 5 |

Fuente: docs/SECURITY.md, «Protección de datos: criterio orientativo»; .agents/skills/data-protection-guideline/assets/checklist.md; .env; entrevista (2026-12-25)

> **Hueco:** no se han evaluado probabilidad y gravedad con una metodología cuantitativa; los valores son orientativos y los riesgos de Fase 6 (bloqueo, cifrado de copias) están abiertos.

## 4. Medidas previstas

| Riesgo | Medida | Estado |
| --- | --- | --- |
| Acceso local no autorizado | Directorios `0700` y ficheros `0600`, nombre interno UUID con `open("xb")`, JupyterLab solo en `127.0.0.1` con token de `.env` y prohibición de `--ip=0.0.0.0` y `--no-token` | Implementado en Fase 1 (`docs/SECURITY.md`) |
| Datos identificativos de contrapartes | Política de alias sin NIF (`CounterpartyService.register_alias`), `iban_last4` sin IBAN completo y sin telemetría | Implementado; fuera de exportaciones e informes (`docs/SECURITY.md`, `docs/status.md`, decisión sobre datos de contrapartes) |
| Nota de enlace | Texto local validado por el servicio, que rechaza NIF, DNI, NIE e IBAN español; fuera de `audit_log` (solo `notes_changed`), de logs, de errores y de exportaciones; conservación de seis años desde la última fecha de los dos movimientos enlazados (CL-11), con purga en Fase 6 | Implementado (`operations/transfer_links.py`); purga pendiente de Fase 6 |
| Alias de enlaces anteriores | Sin manejo histórico: la aplicación está en desarrollo sin datos reales; los enlaces nuevos no crean alias | Decisión del titular (`docs/status.md`, H-07) |
| Fuga de credenciales en logs | `redact_text` y `RedactingFilter`, sin credenciales bancarias ni claves privadas en la aplicación; redacción de importes y rutas absolutas prevista para Fase 6 | Implementado parcialmente (`docs/SECURITY.md`) |
| Pérdida o corrupción local | `BackupService.create_backup` con `sqlite3.Connection.backup()` y manifiesto SHA-256, restauración con confirmación y comprobación de hashes; `PRAGMA integrity_check` y cifrado del ZIP previstos para Fase 6 | Implementado parcialmente (`docs/SECURITY.md`) |
| Copias activas y bloqueo al corregir o borrar | `UPDATE` con `updated_at` y `audit_log` (`before_json`/`after_json`), baja de documentos con confirmación explícita; bloqueo de carteras al rectificar o dar de baja y purga al vencer (plazo orientativo); bloqueo del resto y asientos de exportación previstos para Fase 6 | Implementado parcialmente; hueco el bloqueo del resto de datos (`docs/SECURITY.md`, `docs/CONSTITUTION.md`) |
| Combinación de fuentes propias | Los enlaces combinan movimientos de banco, efectivo y carteras del titular, sin perfilado, predicción, rankings de personas ni cesiones; estado de DPIA «no necesaria en principio» y nota orientativa por combinación de fuentes | Declarado (`docs/CONSTITUTION.md`, `docs/SECURITY.md`) |
| Destinatario FX | Par de divisas y fecha de la consulta a la fuente de tipos EUR/USD (`FX_RATE_SOURCE=frankfurter`); el tipo manual de la conciliación se guarda solo en local y no envía nada al proveedor; como cualquier petición HTTP, también envía al proveedor la IP de origen y las cabeceras. No recibe datos de cuenta, contraparte ni cartera | Uso personal (RGPD 2.2.c); sin análisis de proveedores ni transferencias internacionales; con `FX_RATE_SOURCE=manual` no hay consulta de red |
| Destinatario CoinGecko | Precios cripto de la calculadora del centro de transferencias (`accounting/prices.py`): la consulta a la API pública sin clave lleva solo el identificador del activo y la divisa de cotización; como cualquier petición HTTP, también la IP de origen y las cabeceras. No recibe cuenta, contraparte ni cartera, y ninguna cifra de la calculadora se persiste | Uso personal (RGPD 2.2.c); sin contrato de encargo ni análisis de proveedores o transferencias internacionales |
| Destinatario RPC | Solo lectura: eventos (`eth_getLogs`) y la comprobación de conectividad y `chain_id` (`eth_chainId`) que la persona pulsa en el cuaderno de catálogo; URL con clave en `catalog_networks`, enmascarada en la UI y sustituida por `<endpoint>` en errores; direcciones abreviadas en avisos; nodo propio o local recomendado (RGPD 25 y 32) | Criterio de uso personal cerrado en `docs/status.md` y `docs/SECURITY.md`; sin análisis de proveedores ni transferencias internacionales |
| Envío a herramientas de IA externas | Prohibición documentada de pegar extractos, documentos o datos personales en IA externa y sin cloud ni telemetría; revisar qué datos del repositorio tratan los agentes de desarrollo con modelos remotos (`opencode-go`) | Hueco abierto (`docs/SECURITY.md`, `opencode.json`, `.git/delivery-workflow-models.json`) |
| Trazas locales del ciclo de entrega | `PHOENIX_COLLECTOR_ENDPOINT` apunta solo a `127.0.0.1:6006`, el plugin de opencode envía spans OTLP enmascarando secretos y encola fallos bajo `.phoenix/telemetry-queue/`; retención documentada de 30 días sin purga automática | Configurado localmente; queda revisar el contenido de los spans y la purga (`.env`, `.opencode/plugins/delivery-workflow-phoenix`) |

Fuente: docs/SECURITY.md; docs/CONSTITUTION.md, sección «Datos personales» y «Principios»; docs/status.md; opencode.json; .env; entrevista (2026-12-25)

> **Hueco:** revisar la política de protección de datos aplicable a las sesiones de desarrollo con modelos remotos y completar el bloqueo RGPD, la redacción de importes y rutas, la conservación y el cifrado de copias previstos para Fase 6. Ninguna medida aquí descrita acredita conformidad legal.

## Registro local de trazas

- **Monitoreo local de trazas:** declarado y activo en la configuración de entrega: `setup-phoenix` aplicado para opencode con `PHOENIX_COLLECTOR_ENDPOINT=http://127.0.0.1:6006` en `.env` y plugin `.opencode/plugins/delivery-workflow-phoenix`. Hay una traza por sesión del orquestador y cada subagente es un span hijo; `send.mjs` enmascara secretos, envía un span OTLP en protobuf al colector local y encola los fallos bajo `.phoenix/telemetry-queue/`. `apply` no arranca Phoenix: se inicia con `/start-phoenix` y su estado en marcha aún no se ha comprobado.
- **Dónde se guardan:** trazas y cola en `.phoenix/data` y `.phoenix/telemetry-queue/` (carpeta `.phoenix/` ignorada por git), en el equipo del titular; el colector escucha en `127.0.0.1:6006` con el proyecto `delivery-workflow`.
- **Retención documentada:** 30 días sin purga automática; `reset --drop-data` borra los datos de inmediato (pide `/stop-phoenix` si el proceso sigue vivo).
- **Ámbito y acceso:** sin autenticación y accesible solo desde `127.0.0.1` en este equipo; puede verlas quien tenga acceso al equipo y al puerto local. Límites conocidos de Phoenix: licencia Elastic 2.0, descarga de `arize-phoenix==23.0.0` y dependencias desde PyPI en la primera ejecución, analítica del producto desactivada con `PHOENIX_TELEMETRY_ENABLED=false` y sin recursos externos con `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false`.

Fuente: .env (`PHOENIX_COLLECTOR_ENDPOINT`, sin valores de secretos); .env.example; .opencode/plugins/delivery-workflow-phoenix; .phoenix/; detect de setup-compliance (2026-12-25), `traceMonitoring.declared: true`, `active: true`, `source: .env`, `retentionDays: 30`

> **Hueco:** revisar qué fragmentos del proyecto y de las sesiones entran en los spans antes de compartir o exportar trazas, y establecer una purga o revisión periódica de la retención de 30 días. Esta descripción es un dato a revisar y no una prueba de conformidad.

## Revisión

El titular revisa esta evaluación orientativa junto con `docs/SECURITY.md` antes de aceptar datos de contrapartes o cerrar la Fase 6. Repetir la revisión si cambia el alcance doméstico o las fuentes de datos.

Fuente: entrevista (2026-12-25); docs/CONSTITUTION.md, sección «Alcance»

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.
