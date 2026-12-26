# Constitución

## Objetivo

Ofrecer al titular una herramienta local para trabajar con sus activos fiat euro / crypto assets, conservar justificantes y preparar información fiscal del IRPF español para revisión de un profesional cualificado, sin ceder la custodia de los datos.

## Alcance

**Entra**

- Registro, consulta y corrección auditada de operaciones y movimientos de efectivo.
- Almacenamiento privado local de justificantes con SHA-256, validación y baja confirmada.
- Exportación CSV/XLSX y copias de seguridad locales verificadas por manifiesto.
- Importación manual de extractos, sincronización on-chain de solo lectura, conciliación y cálculo fiscal orientativo (fases 2 a 5, pendientes).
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
- La fiscalidad se calculará en la Fase 5 como información para revisión profesional; hoy la aplicación no calcula impuestos ni presenta declaraciones y no sustituye al asesor cualificado.

## Datos personales

- **Rol en el tratamiento:** responsable (el titular persona física decide la finalidad y los medios del tratamiento local).
- **Interesados:** el titular del proyecto y las contrapartes que aparezcan en sus operaciones personales y justificantes. No se prevén menores de 14 años.
- **Categorías especiales:** no. No se recogen datos de salud, origen étnico o racial, opiniones políticas, convicciones religiosas o filosóficas, afiliación sindical, datos genéticos o biométricos, vida u orientación sexual.
- **Base jurídica declarada:** consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal (RGPD 6.1.a y RGPD 2.2.c), para la gestión patrimonial local y la preparación de información fiscal. Para las carteras propias, la base es el uso exclusivamente personal (RGPD 2.2.c), que sustituye al consentimiento; condición de uso personal, CL-04. Excepción: la consulta de lectura al RPC transmite la dirección de la cartera al proveedor, que trata por su cuenta (RGPD 4.9, sin contrato de encargo; DP-10, CL-06), con interpretación estricta de la exclusión; titulares y jurisdicciones en `docs/SECURITY.md`. Valoración orientativa, no certificación.
- **Estado de la DPIA:** no necesaria en principio para el alcance local y personal, sin perfilado, predicción ni tratamiento a gran escala.
- **Bloqueo y supresión:** las carteras propias se bloquean al darlas de baja y al rectificarlas, hasta el 31 de diciembre del sexto año natural posterior al del evento, y después se destruyen por purga explícita (RF-18 a RF-21; CL-04). El plazo de seis años es un criterio prudencial de la persona: cuatro años de obligación legal (LGT art. 66.a; LIRPF art. 104.1) más dos de margen; no se invoca RGPD 6.1.c ni 17.3.b como obligación (CL-05). El resto de datos sigue con la baja confirmada de documentos y el registro de auditoría `before`/`after`; el bloqueo de asientos de exportación queda previsto para la Fase 6.
