# Constitución

## Objetivo

Ofrecer al titular una herramienta local para trabajar con sus activos fiat euro / crypto assets, conservar justificantes y preparar información fiscal del IRPF español para revisión de un profesional cualificado, sin ceder la custodia de los datos.

## Alcance

**Entra**

- Registro, consulta y corrección auditada de operaciones y movimientos de efectivo.
- Almacenamiento privado local de justificantes con SHA-256, validación y baja confirmada.
- Exportación CSV/XLSX y copias de seguridad locales verificadas por manifiesto.
- Sincronización bancaria AIS de solo lectura como entrada de datos de Revolut, sincronización on-chain de solo lectura, conciliación y cálculo fiscal orientativo.
- Verificación automática de fronteras de capas y pruebas.

**Queda fuera**

- Acceso automatizado a cuentas bancarias, credenciales bancarias y Open Banking.
- Envío de transacciones, firma de mensajes o custodia de claves privadas.
- Presentación de declaraciones, modelos informativos (172, 173, 721) o asesoramiento fiscal vinculante.
- Servicios de pago, bases de datos hosted, almacenamiento cloud y envío de datos a IA externa.

## Principios

- Todo dato y ejecución permanece en el equipo del titular, salvo las consultas de lectura a los RPC configurados, que reciben la dirección de la cartera consultada, los rangos de bloques, la IP de origen y las cabeceras HTTP; las dependencias y los RPC previstos son de código abierto o públicos y no generan suscripción (ver `pyproject.toml` y `requirements.txt`).
- Los importes y cantidades se representan con `Decimal`; está prohibido `float` en datos financieros, esquemas de entrada y exportación.
- Las correcciones se registran con `UPDATE` sobre la fila, `updated_at` y un asiento `audit_log` con `before_json` y `after_json`; se conservan `raw_payload`, las importaciones originales y los ficheros cargados. El borrado de documentos exige confirmación explícita.
- La UI no importa modelos ORM ni Web3; las integraciones externas quedan aisladas y son de solo lectura, y las fronteras se verifican con `import-linter`.
- Los tokens, contraseñas y claves se redactan en logging y no aparecen en cuadernos ni en el historial de git.
- La documentación y los comentarios del código no citan números de issues ni URLs del forge, y se escriben en español declarativo y concreto.
- La fiscalidad está pendiente de implementación como información para revisión profesional; hoy la aplicación no calcula impuestos ni presenta declaraciones y no sustituye al asesor cualificado.

## Datos personales

- **Rol en el tratamiento:** responsable (el titular persona física decide la finalidad y los medios del tratamiento local).
- **Interesados:** el titular del proyecto y las contrapartes que aparezcan en sus operaciones personales y justificantes. No se prevén menores de 14 años.
- **Categorías especiales:** no. No se recogen datos de salud, origen étnico o racial, opiniones políticas, convicciones religiosas o filosóficas, afiliación sindical, datos genéticos o biométricos, vida u orientación sexual.
- **Base jurídica declarada:** uso exclusivamente personal y doméstico (RGPD 2.2.c), para la gestión patrimonial local y la preparación de información fiscal. La sincronización on-chain solo consulta el RPC registrado en `catalog_networks` con la dirección de la cartera y rangos de bloques. Mientras el uso siga siendo personal, no se realizan valoraciones de proveedores RPC, contratos ni transferencias internacionales.
- **Estado de la DPIA:** no necesaria en principio para el alcance local y personal, sin perfilado, predicción ni tratamiento a gran escala.
- **Bloqueo y supresión:** las carteras propias se bloquean al darlas de baja y al rectificarlas, hasta el 31 de diciembre del sexto año natural posterior al del evento, y después se destruyen por purga explícita. El plazo de seis años es un criterio prudencial de la persona: cuatro años de obligación legal (LGT art. 66.a; LIRPF art. 104.1) más dos de margen; no se invoca RGPD 6.1.c ni 17.3.b como obligación. Los movimientos de efectivo y sus asientos de auditoría siguen el mismo criterio de seis años desde cada evento (alta o corrección), hasta el 31 de diciembre del sexto año natural posterior, con bloqueo y purga explícita implementados. Los enlaces de transferencia y su nota siguen el mismo criterio prudencial de seis años, contado desde la última fecha de los dos movimientos enlazados (`link_date`), hasta el 31 de diciembre del sexto año natural posterior a esa fecha, con bloqueo y purga explícita implementados; para la nota no es obligación legal (CL-11). La finalidad y la base jurídica no cambian. El resto de datos sigue con la baja confirmada de documentos y el registro de auditoría `before`/`after`; cualquier otra fila con datos personales puede bloquearse y purgarse solo con confirmación explícita: `wallets` y `audit_log` guardan la marca en su propia columna `blocked_until`, sin fila en `retention_blocks`, y las demás tablas usan `retention_blocks`. Al purgar un movimiento de efectivo o bancario bloqueado y vencido, `RetentionService` desactiva primero los enlaces activos de los que es pata, con asiento `deactivate`, y la purga bancaria conserva la ficha `documents` y su fichero anulando solo la referencia. Las exportaciones de operaciones, efectivo e inventario dejan asiento en `audit_log`.
