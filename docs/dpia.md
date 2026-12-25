<!-- setup-compliance sha256=0927b0c86064e0562680958753fd6c869ed9f827493e5c6599ccaa37f0800aac -->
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

La aplicación trata en el equipo del titular datos de operaciones y movimientos de efectivo, justificantes (`.pdf`, imágenes, `.csv`, `.xlsx`, `.txt`), metadatos de documentos con SHA-256, alias de contrapartes sin NIF, últimos cuatro dígitos de IBAN y direcciones públicas propias de Base y Polygon PoS. La finalidad es la gestión patrimonial local, la conservación de justificantes y la preparación de información fiscal orientativa del IRPF español para revisión de un profesional cualificado. No hay servidor ni cuentas de usuario; la base SQLite (`data/app.db`), los justificantes (`private_documents/`) y los respaldos (`backups/`) permanecen en local. La lectura bancaria AIS de Revolut (Enable Banking) y la sincronización on-chain de solo lectura están en curso; el plazo de conservación y el mecanismo de bloqueo están previstos para la Fase 6.

Fuente: docs/CONSTITUTION.md, secciones «Objetivo» y «Alcance»; docs/SECURITY.md, «Arranque y superficie de red», «Almacenamiento y permisos» y «Corrección, borrado y auditoría»; README.md, «Lectura autónoma de Revolut»; docs/status.md

> **Hueco:** plazo concreto de conservación y destino final de las copias de seguridad y de los `raw_payload` al cerrar el ciclo de vida (previstos para Fase 6).

## 2. Necesidad y proporcionalidad

Base jurídica declarada: consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal (RGPD 6.1.a y RGPD 2.2.c), valoración orientativa no certificada. Los datos de contrapartes se limitan a un alias elegido por el titular y sin NIF, con exclusión doméstica documentada en la decisión CL-01. La minimización se aplica mediante alias sin identificadores, `iban_last4` sin IBAN completo y permisos restrictivos por defecto (`0700`/`0600`).

Fuente: docs/CONSTITUTION.md, sección «Datos personales» y «Principios»; docs/SECURITY.md, «Secretos, logs y cuadernos» y «Protección de datos: criterio orientativo»; docs/status.md, H-05 y CL-01

> **Hueco:** si el tratamiento de datos de terceros dejara de acogerse a la exclusión del art. 2.2.c, habría que documentar una base jurídica específica y la información al interesado (DP-02, DP-06).

## 3. Riesgos para los derechos de los interesados

| Riesgo | Probabilidad | Gravedad | Ítem y artículo |
| --- | --- | --- | --- |
| Acceso local no autorizado a justificantes, operaciones o respaldos por permisos laxos o exposición del servidor | Baja | Alta | DP-09 (RGPD 25), DP-11 (RGPD 32, LOPDGDD 5) |
| Incorporación de NIF, IBAN completo u otros datos identificativos de contrapartes | Media | Media | DP-01 (RGPD 5), DP-09 (RGPD 25) |
| Fuga de credenciales o claves en registros, excepciones o cuadernos | Media | Alta | DP-11 (RGPD 32, LOPDGDD 5) |
| Pérdida o corrupción de la base local y de los documentos | Baja | Alta | DP-11 (RGPD 32) |
| Copias activas o ausencia de bloqueo al corregir o borrar datos personales | Media | Media | DP-07 (RGPD 15 a 21), DP-13 (LOPDGDD 32) |
| Combinación de fuentes propias (banca AIS, on-chain y justificantes) sin perfilado | Baja | Baja | DP-14 (RGPD 35) |
| Envío de fragmentos del proyecto o datos personales a servicios o herramientas de IA externas | Media | Alta | DP-10 (RGPD 28, LOPDGDD 28), DP-11 (RGPD 32) |

Fuente: docs/SECURITY.md, «Protección de datos: criterio orientativo»; .agents/skills/data-protection-guideline/assets/checklist.md; entrevista (2026-12-25)

> **Hueco:** no se han evaluado probability y gravedad con una metodología cuantitativa; los valores son orientativos y los riesgos de Fase 6 (bloqueo, cifrado de copias) están abiertos.

## 4. Medidas previstas

| Riesgo | Medida | Estado |
| --- | --- | --- |
| Acceso local no autorizado | Directorios `0700` y ficheros `0600`, nombre interno UUID con `open("xb")`, JupyterLab solo en `127.0.0.1` con token de `.env` y prohibición de `--ip=0.0.0.0` y `--no-token` | Implementado en Fase 1 (`docs/SECURITY.md`) |
| Datos identificativos de contrapartes | Política de alias sin NIF (`CounterpartyService.register_alias`), `iban_last4` sin IBAN completo y sin telemetría | Implementado (`docs/SECURITY.md`, `docs/status.md` H-05) |
| Fuga de credenciales en logs | `redact_text` y `RedactingFilter`, sin credenciales bancarias ni claves privadas en la aplicación; redacción de importes y rutas absolutas prevista para Fase 6 | Implementado parcialmente (`docs/SECURITY.md`) |
| Pérdida o corrupción local | `BackupService.create_backup` con `sqlite3.Connection.backup()` y manifiesto SHA-256, restauración con confirmación y comprobación de hashes; `PRAGMA integrity_check` y cifrado del ZIP previstos para Fase 6 | Implementado parcialmente (`docs/SECURITY.md`) |
| Copias activas y bloqueo al corregir o borrar | `UPDATE` con `updated_at` y `audit_log` (`before_json`/`after_json`), baja de documentos con confirmación explícita; bloqueo RGPD y asientos de exportación previstos para Fase 6 | Implementado parcialmente; hueco el bloqueo (`docs/SECURITY.md`, `docs/CONSTITUTION.md`) |
| Combinación de fuentes propias | Sin perfilado, predicción ni rankings de personas; estado de DPIA «no necesaria en principio» y nota orientativa por combinación de fuentes | Declarado (`docs/CONSTITUTION.md`, `docs/SECURITY.md` DP-14) |
| Envío a herramientas de IA externas | Prohibición documentada de pegar extractos, documentos o datos personales en IA externa y sin cloud ni telemetría; revisar qué datos del repositorio tratan los agentes de desarrollo con modelos remotos (`opencode-go`) | Hueco abierto (`docs/SECURITY.md`, `opencode.json`, `.git/delivery-workflow-models.json`) |

Fuente: docs/SECURITY.md; docs/CONSTITUTION.md, sección «Datos personales» y «Principios»; docs/status.md; opencode.json; entrevista (2026-12-25)

> **Hueco:** revisar la política de protección de datos aplicable a las sesiones de desarrollo con modelos remotos y completar el bloqueo RGPD, la redacción de importes y rutas, la conservación y el cifrado de copias previstos para Fase 6. Ninguna medida aquí descrita acredita conformidad legal.

## Registro local de trazas

- **Monitoreo local de trazas:** sin señales de un registro local activo o declarado; no se activa ni configura monitoreo en esta evaluación.
- **Dónde se guardan:** no aplica en el estado actual.
- **Retención documentada:** la política de 30 días corresponde a un eventual registro local con Phoenix y no está activa en este proyecto.
- **Ámbito y acceso:** no aplica en el estado actual.

Fuente: detect de setup-compliance (2026-12-25), `traceMonitoring.declared: false`, `traceMonitoring.active: false`, `source: null`; entrevista (2026-12-25)

> **Hueco:** si se activa un registro local de trazas, documentar qué trazas se guardan en `.phoenix/`, la retención de 30 días sin purga automática, quién puede verlas y sus límites conocidos (sin autenticación, acceso solo desde `127.0.0.1`, licencia Elastic 2.0 y descarga de PyPI en la primera ejecución), como dato a revisar y no como prueba de conformidad.

## Revisión

El titular revisa esta evaluación orientativa junto con `docs/SECURITY.md` antes de aceptar datos de contrapartes, activar fuentes externas adicionales o cerrar la Fase 6. Repetir la revisión si cambian las fuentes de datos, el alcance doméstico, la incorporación de modelos de inferencia o el registro de trazas, o si se activa un servicio externo que reciba datos personales.

Fuente: entrevista (2026-12-25); docs/CONSTITUTION.md, sección «Alcance»

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.
