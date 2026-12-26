# Seguridad y privacidad

La aplicación es local-first: el titular ejecuta todo en su propio equipo, la base SQLite (`data/app.db`), los justificantes (`private_documents/`) y las copias (`backups/`) permanecen en local y no existe servidor ni cuenta de usuario. El coste recurrente es €0/mes, sin delegar custodia ni tratamiento a terceros.

## Arranque y superficie de red

- El arranque está documentado en `README.md` y `src/crypto_manager/ui/launcher.py`: JupyterLab solo en `127.0.0.1` (puerto 8888 por defecto, configurable con `JUPYTER_PORT`) con el token de `.env`. `src/crypto_manager/config/` no contiene arranque de JupyterLab.
- Están prohibidos `--ip=0.0.0.0`, `--no-token`, `--allow-root` y el reenvío del puerto a redes públicas o compartidas.
- El único tráfico saliente de la Fase 2 son las consultas de solo lectura a los endpoints RPC configurados: `BASE_RPC_URL` (por defecto `https://mainnet.base.org`) y `POLYGON_RPC_URL` (por defecto `https://polygon.drpc.org`), que pueden sustituirse por otro público o por un nodo local. La sincronización por cartera del explorador usa esos mismos endpoints. `SYNC_ON_STARTUP` en `.env.example` está reservado y hoy no activa ninguna tarea; la sincronización se lanza desde la pestaña Wallets. Las consultas de FX histórico (Fase 5) son futuras; la importación bancaria de Fase 3 es manual y no usa red ni credenciales.
- Queda prohibido pegar extractos, documentos o datos personales en herramientas de IA externa; las revisiones fiscales se hacen con un profesional cualificado.

## Almacenamiento y permisos

- `Settings.ensure_directories()` crea `private_documents/`, `backups/` y el directorio de `data/app.db` con permisos `0700` en sistemas POSIX, y aplica `0600` al fichero SQLite cuando ya existe.
- `DocumentService.upload` guarda cada fichero como `private_documents/<uuid>.<ext>` con apertura `open("xb")` (sin sobrescribir) y `chmod(0o600)`. El nombre original queda solo como metadato (`original_filename`) y `storage_path` conserva el nombre interno; `Document` registra `sha256`, `file_type`, `mime_type` y `file_size`.
- Validación implementada: extensión dentro de `ALLOWED_DOCUMENT_EXTENSIONS` (`.pdf,.jpg,.jpeg,.png,.csv,.xlsx,.txt`), fichero no vacío y tamaño `<= MAX_DOCUMENT_SIZE_BYTES` (10485760 bytes por defecto). La cabecera mágica se comprueba **solo** para `.pdf` (`%PDF-`), `.jpg`/`.jpeg` (`\xff\xd8\xff`) y `.png` (`\x89PNG\r\n\x1a\n`); `.csv`, `.txt` y `.xlsx` se validan por extensión y tamaño.
- `DocumentService.resolve_path` rechaza rutas absolutas y resuelve la ruta con `Path.resolve()`, verificando `is_relative_to(documents_dir)`; `_sanitize_filename` rechaza `/`, `\`, `..` y bytes nulos.
- El borrado de un documento exige `confirm_delete=True` y la casilla de confirmación de la UI; elimina fichero y fila y registra en `audit_log` el `before_json` con `after_json=None`.

## Secretos, logs y cuadernos

- La aplicación no guarda contraseñas bancarias, tokens de Open Banking ni claves privadas; `bank_accounts` solo prevé `iban_last4` y `external_account_id`, sin IBAN completo.
- `redact_text` y `RedactingFilter` (`src/crypto_manager/config/logging.py`) redactan patrones de credenciales: nombres de clave con `=` o `:`, `Bearer`, claves hexadecimales `0x` de 64 caracteres, `sk-`, `gh[pousr]_` y JWT. `configure_logging` instala el filtro sin registrar los ajustes. La UI muestra `redact_text(str(exc))`.
- **Límite actual:** el filtro no redacta importes ni rutas absolutas; esa mejora queda prevista para la Fase 6.
- Los cuadernos no contienen literales de token ni claves; `.env` y `data/` están excluidos del control de versiones en `.gitignore`.
- La carga del cuaderno `wallet_explorer.ipynb` solo lee la base local y no pide credenciales. Su botón «Sincronizar cartera» consulta el RPC de lectura de la red de la cartera seleccionada, con la URL RPC solo en memoria, sin firma ni claves privadas. Las direcciones de contraparte solo se muestran en la aplicación local, abreviadas en avisos y errores, y no entran en exportaciones ni en `raw_payload`.

## Blockchain y cuentas bancarias

- Las integraciones on-chain son de solo lectura: `RpcClient` usa `eth_chainId`, `eth_blockNumber`, `eth_getBlockByNumber` (timestamp del bloque para fijar la fecha de inicio) y `eth_getLogs` del evento `Transfer`; no hay firma, `eth_sendRawTransaction` ni claves privadas. La sincronización por cartera (`WalletService.sync_wallet`) usa los mismos métodos y solo lee los eventos de la cartera seleccionada.
- El RPC público configurado por defecto actúa como destinatario de datos (RGPD 4.9), no como encargado (RGPD 28.3). En cada `eth_getLogs` recibe la dirección de la cartera en los filtros, los rangos de bloques, la IP de origen y las cabeceras HTTP de la petición. La persona acepta usarlo sin contrato de encargo. Un nodo propio o local se recomienda por minimización y seguridad (RGPD 25 y 32), no como requisito.
- La dirección pública de la cartera se trata como dato público técnico en esta finalidad, sin obligaciones nuevas (RGPD 4.1). Se mantiene la regla de abreviarla en avisos y errores de la UI.
- La ubicación de los endpoints RPC depende del proveedor configurado en `.env`; no se fija en la aplicación (CL-02; RGPD 25 y 32). El uso es exclusivamente personal y local, sin distribución ni datos de terceros, por lo que el RGPD no se aplica por ámbito personal (CL-02; RGPD 2.2.c); estas notas son orientativas.
- La IP de origen y las cabeceras HTTP de cada petición al RPC se reconocen como datos personales técnicos si el RGPD llegara a aplicar, y se documentan aquí y en `docs/dpia.md` sin añadir obligaciones al uso personal (CL-02; RGPD 4.1 y 44). Los artículos 44 a 49 se citan de conocimiento y no están verificados en el Diario Oficial.
- Ante un fallo del RPC, `error_summary` guarda el tipo de error y el mensaje, con el endpoint sustituido por un marcador, pasados por `redact_text` y truncados a 500 caracteres; la ejecución queda como fallida y la siguiente reanuda desde el último bloque completado.
- **Límites declarados:** no hay detección de reorganizaciones (los eventos se guardan como `confirmed` con `reorged_at` vacío) y la confirmación es por lote (CB-06): un fallo o corte solo pierde el lote en curso y los lotes ya confirmados quedan en `sync_history`. `src/crypto_manager/config/constants.py` fija los contratos verificados soportados y las pruebas rechazan despliegues puenteados o contratos no reconocidos.
- La lectura bancaria es Open Banking PSD2 de solo lectura vía Enable Banking (AISP registrado): consentimiento SCA del titular, RSA local en `.env` fuera del repositorio, sin credenciales de Revolut ni scraping, limitada a `GET /accounts/*`. No se usan credenciales bancarias propias; `banking/revolut_statements.py` declara un proveedor sin credenciales ni scraping, y la importación efectiva de extractos llega en Fase 3.

## Corrección, borrado y auditoría

- Las correcciones de `operations`, `cash_movements` y `documents` aplican `UPDATE` con `updated_at` y escriben `audit_log` mediante `record_audit` con `before_json` y `after_json` (`src/crypto_manager/repositories/audit.py`). La traza conserva el estado previo en `before_json` y los payloads `raw_payload` y ficheros originales permanecen intactos.
- Hoy no hay mecanismo de bloqueo RGPD ni asientos de bloqueo o exportación en `audit_log`; están previstos para la Fase 6 y conforme a la política de minimización y al alcance doméstico documentado en `docs/status.md`.

## Copias de seguridad

- `BackupService.create_backup` confirma cambios pendientes de la sesión, copia `data/app.db` con `sqlite3.Connection.backup()`, incluye `private_documents/` y genera `manifest.json` con SHA-256 de cada fichero. El ZIP resultante en `backups/` se crea con `chmod(0o600)` y nombre `backup_<UTC>.zip` (o `backup_<UTC>_<etiqueta>.zip` si se pasa `label`). La copia es manual, sin programación automática ni destinos cloud.
- `restore_backup` exige `confirm=True`, rechaza rutas inseguras en el ZIP (`_safe_member`), comprueba los hashes del manifiesto y la cabecera `SQLite format 3\x00` de `app.db`, y solo entonces reemplaza la base y los documentos con vuelta atrás si falla.
- **Mejora prevista para Fase 6:** ejecutar `PRAGMA integrity_check` y comprobar entradas de `audit_log` durante la restauración, además de cifrar el ZIP con una clave gestionada por el titular.

## Protección de datos: criterio orientativo

`docs/CONSTITUTION.md` declara la base jurídica del tratamiento local (consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal, RGPD 6.1.a y 2.2.c). Esta sección aplica el checklist de `data-protection-guideline` como orientación, no como certificación de cumplimiento:

| Ítem  | Estado y aplicación                                                                                                                                                                                     | Artículos                   |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------- |
| DP-01 | Política confirmada de alias sin NIF (`CounterpartyService`); implementado parcialmente: finalidad por tabla y campo en `docs/ERD.md` y campos mínimos; plazo de conservación y bloqueo pendientes de Fase 6.                                                         | RGPD 5                      |
| DP-02 | Declarada para datos propios del titular; datos de contrapartes limitados a alias y alcance doméstico (CL-01 y CL-03 resueltas, orientativas; fuentes CELEX 32016R0679, CELEX 62017CJ0025 y checklist `data-protection-guideline` v0.1.0; la guía empaqueta el texto de los arts. 6 y 14 (incluido 14.5), pero no el de 2.2.c ni 4.1, que se citan sin consultar su texto oficial). Los datos de contraparte permanecen en local y no entran en exportaciones ni informes (RNF-08). Si la condición de uso personal cambia, rige CB-07. | RGPD 6, RGPD 2.2.c          |
| DP-06 | El cuaderno declara el alcance local; la información completa de derechos queda prevista para la Fase 6.                                                                                                | RGPD 12, 13, 14, LOPDGDD 11 |
| DP-07 | Exportación CSV/XLSX de operaciones, efectivo e inventario y acceso directo a los datos locales; bloqueo, limitación y oposición quedan previstos para Fase 6.                                          | RGPD 15 a 21                |
| DP-09 | Implementado: alias sin NIF para contrapartes, permisos `0700`/`0600`, sin IBAN completo y sin telemetría. La sincronización por cartera toca solo la cartera seleccionada, nunca todas ni la red.                                                                                                      | RGPD 25                     |
| DP-10 | El RPC público por defecto recibe la dirección de la cartera, los rangos de bloques, la IP y las cabeceras HTTP; es destinatario sin contrato de encargo, decisión de la persona. Nodo propio recomendado, no exigido. | RGPD 4.9, 28.3, 25, 32      |
| DP-11 | Implementado parcialmente: `RedactingFilter` para credenciales, control de acceso del sistema operativo y respaldo verificado por hashes; redacción de importes y rutas absolutas prevista para Fase 6. | RGPD 32, LOPDGDD 5          |
| DP-12 | `audit_log` registra altas, correcciones, vinculaciones y bajas confirmadas; sin asientos todavía de bloqueo ni exportación.                                                                            | RGPD 33, 34                 |
| DP-13 | Bloqueo antes de destruir datos personales previsto para Fase 6, ligado a la política de conservación documentada.                                                                                                                 | LOPDGDD 32                  |
| DP-14 | Sin perfilado, predicción ni rankings de personas; nota orientativa por combinación de fuentes propias.                                                                                                 | RGPD 35                     |

