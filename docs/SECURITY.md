# Seguridad y privacidad

La aplicación es local-first: el titular ejecuta todo en su propio equipo, los datos financieros y los justificantes permanecen en `data/` y no existe un servidor ni una cuenta de usuario. El objetivo de coste recurrente €0 se consigue sin delegar custodia ni tratamiento a terceros.

## Arranque y superficie de red

- JupyterLab escucha únicamente en `127.0.0.1` y exige token o contraseña: `uv run jupyter lab --ip=127.0.0.1 --port=8888 --ServerApp.token=<token>` o contraseña configurada con `jupyter server password`. El token se guarda en `.env` (excluido de git) y no se escribe en cuadernos ni en logs.
- Están prohibidos `--ip=0.0.0.0`, `--no-token`, `--allow-root` y el reenvío de puerto a redes públicas o compartidas. Si el equipo está expuesto a una red no confiable, se cierra el servicio antes de introducir datos.
- El único tráfico saliente son consultas HTTP de solo lectura a RPC públicos y, si se activa, a Frankfurter para pares de divisas y fechas. Estas peticiones no envían documentos, importes, IBAN, direcciones de cartera ni identificadores personales: solo el par de divisas y la fecha, o el filtro de logs on-chain de una dirección que el titular decide consultar.
- No se instala ningún agente, SDK ni extensión que envíe el contenido de los cuadernos o de la base de datos a un servicio de IA externa. Queda prohibido pegar extractos, documentos o datos personales en herramientas de IA externa; Las revisiones fiscales se hacen con un profesional cualificado bajo el criterio que el titular acuerde.

## Almacenamiento y permisos

- `data/` contiene `app.db`; `private_documents/` guarda los justificantes y `backups/` las copias locales (rutas configurables en `Settings.documents_dir` y `Settings.backup_dir`). Se crean con permisos `0700` y ficheros `0600`; `.gitignore` excluye `data/`, `private_documents/`, `backups/`, `.env` y `.ipynb_checkpoints/`.
- Los justificantes se guardan en `private_documents/<uuid>.<ext>` con nombre no derivado del nombre original. `documents.ruta_relativa` solo almacena esa ruta relativa; `nombre_original` es metadato de visualización y nunca se usa para construir rutas.
- Validación de ficheros: se comprueba el tipo por cabecera de bytes (no por extensión), se rechazan formatos fuera de la lista permitida (`.pdf`, `.jpg`, `.jpeg`, `.png`, `.csv`, `.xlsx`, `.txt`) y se limita el tamaño a 10 MB (`Settings.max_document_size_bytes`). Antes de escribir, se resuelve la ruta con `Path.resolve()` y se verifica que permanece dentro de `private_documents/`; cualquier `..`, enlace simbólico o ruta absoluta se rechaza con error `VALIDATION`.
- Se registra `sha256`, `mime_type`, `tamano_bytes` y fecha en `documents`. El fichero original jamás se sobrescribe.

## Secretos, logs y cuadernos

- La aplicación no guarda contraseñas bancarias, tokens de Open Banking, claves privadas ni frases semilla. `bank_accounts` almacena solo un hash del IBAN y una máscara de los últimos cuatro caracteres.
- `src/crypto_manager/config/logging.py` aplica `RedactingFilter` y `redact_text`, que eliminan claves de entorno, tokens, rutas absolutas de `data/`, importes e identificadores de operación antes de emitir cualquier línea. Los errores de dominio muestran `code` y mensaje legible; la causa técnica queda en el registro local saneado (R-ERR-04, R-ERR-12, R-ERR-16).
- Los cuadernos no contienen literales de token, IBAN completos, NIF ni claves; leen la configuración de `.env` o de variables de entorno. Antes de compartir un cuaderno o exportar, se revisa que las celdas no impriman datos personales.
- Si se detecta un secreto en un fichero del repositorio, se detiene el trabajo, se nombra el fichero sin copiar el valor y se rota la credencial antes de continuar.

## Blockchain y cuentas bancarias

- Las integraciones on-chain son de solo lectura: `eth_getLogs`, `eth_call` y consultas de bloque mediante Web3.py sobre HTTP. No existe firma, `eth_sendRawTransaction` ni acceso a claves privadas.
- No se usan credenciales bancarias ni APIs de Open Banking. Los movimientos de Revolut España se incorporan mediante exportación manual CSV/XLSX (motivo verificado en `docs/ZERO-COST-AUDIT.md`).

## Borrado, bloqueo y auditoría

- El borrado de ficheros y el bloqueo de datos personales requieren confirmación explícita del titular (por ejemplo reescribir el nombre del fichero o una frase de confirmación en el widget); no se ejecutan por una acción accidental ni de forma automática.
- Los registros financieros originales no se borran ni editan: las correcciones crean asientos nuevos enlazados al original. `audit_log` es de solo inserción y guarda actor, acción, motivo y fecha, sin secretos.
- Cuando se solicite suprimir datos personales, se bloquean para dejar de tratarlos y mostrarlos y se conservan mientras lo exija la obligación fiscal; agotado ese plazo, se destruyen previa confirmación (LOPDGDD 32, de carácter orientativo).

## Copias de seguridad

- El respaldo es una acción local explícita del titular: copia del fichero `data/app.db` mediante el mecanismo de copia en línea de SQLite y copia de `private_documents/` a `backups/` en un medio cifrado bajo su control. Sin destinos cloud ni sincronización automática con terceros.
- La restauración comprueba la integridad referencial (`PRAGMA foreign_keys=ON`, `PRAGMA integrity_check`) y los hashes registrados en `documents` y `audit_log` antes de dar los datos por válidos.
- Se recomienda conservar al menos una copia cifrada fuera del equipo y verificar la restauración tras cada cambio de esquema de Alembic.

## Protección de datos: criterio orientativo

`docs/CONSTITUTION.md` declara el tratamiento de datos personales del titular y de sus contrapartes. Esta sección aplica el checklist de `data-protection-guideline` como orientación, no como certificación de cumplimiento:

| Ítem | Aplicación en el proyecto | Artículos |
| --- | --- | --- |
| DP-01 | Finalidad por tabla documentada en `docs/ERD.md`; conservación ligada a la obligación fiscal y bloqueo posterior. | RGPD 5 |
| DP-02 | Base jurídica declarada en `docs/CONSTITUTION.md`: obligación legal para datos fiscales e interés legítimo del titular para la gestión de sus propias finanzas. Los datos de terceros contrapartes quedan sujetos a revisión (ver `docs/ASSUMPTIONS.md`). | RGPD 6 |
| DP-06 | La interfaz indica al titular qué datos registra, con qué finalidad y cómo ejercer sus derechos; los datos de terceros se limitan a un alias elegido por el titular. | RGPD 12, 13, 14, LOPDGDD 11 |
| DP-07 | Vía de acceso, rectificación por asiento nuevo, limitación, bloqueo, portabilidad en CSV/XLSX y oposición sobre los datos locales. | RGPD 15 a 21 |
| DP-09 | Valores por defecto restrictivos: almacenamiento local, permisos `0700`, sin IBAN completo, sin NIF de contrapartes y sin telemetría. | RGPD 25 |
| DP-11 | Control de acceso del sistema operativo, filtro de secretos en logs, sin envío de datos personales a terceros, respaldo local cifrado y restauración verificable. | RGPD 32, LOPDGDD 5 |
| DP-12 | `audit_log` y `sync_history` dejan registro de altas, rectificaciones, bloqueos, exportaciones y accesos a orígenes externos para detectar incidentes. | RGPD 33, 34 |
| DP-13 | La supresión bloquea los datos antes de destruirlos al terminar el plazo fiscal. | LOPDGDD 32 |
| DP-14 | Sin perfilado, predicción ni rankings de personas; se combina información de varias fuentes propias en un único cuaderno local, por lo que se registra una nota de evaluación orientativa. | RGPD 35 |

Las dudas sobre la base jurídica de datos de terceros, la aplicación de la regla anti-recompra y las obligaciones informativas 172/173/721 están recogidas como consultas legales en `docs/ASSUMPTIONS.md`. Este documento no constituye asesoramiento jurídico ni certificación de cumplimiento.
