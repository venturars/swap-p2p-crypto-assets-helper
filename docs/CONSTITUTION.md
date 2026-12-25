# Constitución

## Objetivo

Ofrecer al titular una herramienta local para consolidar sus activos EUR/USDC (Revolut España, efectivo, Base y Polygon PoS), conservar justificantes y preparar información fiscal del IRPF español para revisión de un profesional cualificado, con coste recurrente €0 y sin ceder la custodia de los datos.

## Alcance

**Entra**

- Registro, consulta y corrección auditada de operaciones y movimientos de efectivo (Fase 1).
- Almacenamiento privado local de justificantes con SHA-256, validación y baja confirmada (Fase 1).
- Exportación CSV/XLSX y copias de seguridad locales verificadas por manifiesto (Fase 1).
- Importación manual de extractos, sincronización on-chain de solo lectura, conciliación y cálculo fiscal orientativo (fases 2 a 5, pendientes).
- Verificación automática de fronteras de capas y pruebas.

**Queda fuera**

- Acceso automatizado a cuentas bancarias, credenciales bancarias y Open Banking.
- Envío de transacciones, firma de mensajes o custodia de claves privadas.
- Presentación de declaraciones, modelos informativos (172, 173, 721) o asesoramiento fiscal vinculante.
- Servicios de pago, bases de datos hosted, almacenamiento cloud y envío de datos a IA externa.

## Principios

- Todo dato y ejecución permanece en el equipo del titular; las dependencias y los RPC previstos son de código abierto o públicos y no generan suscripción (ver `pyproject.toml` y `requirements.txt`).
- Los importes y cantidades se representan con `Decimal`; está prohibido `float` en datos financieros, esquemas de entrada y exportación.
- Las correcciones se registran con `UPDATE` sobre la fila, `updated_at` y un asiento `audit_log` con `before_json` y `after_json`; se conservan `raw_payload`, las importaciones originales y los ficheros cargados. El borrado de documentos exige confirmación explícita.
- La UI no importa modelos ORM ni Web3; las integraciones externas quedan aisladas y son de solo lectura, y las fronteras se verifican con `import-linter`.
- Los tokens, contraseñas y claves se redactan en logging y no aparecen en cuadernos ni en el historial de git.
- La documentación y los comentarios del código no citan números de issues ni URLs del forge, y se escriben en español declarativo y concreto.
- La fiscalidad se calculará en la Fase 5 como información para revisión profesional; hoy la aplicación no calcula impuestos ni presenta declaraciones y no sustituye al asesor cualificado.

## Datos personales

- **Rol en el tratamiento:** responsable (el titular persona física decide la finalidad y los medios del tratamiento local).
- **Interesados:** el titular del proyecto y las contrapartes que aparezcan en sus operaciones personales y justificantes. No se prevén menores de 14 años; si los hubiera, se bloquea su registro hasta revisión (H-05).
- **Categorías especiales:** no. No se recogen datos de salud, origen étnico o racial, opiniones políticas, convicciones religiosas o filosóficas, afiliación sindical, datos genéticos o biométricos, vida u orientación sexual.
- **Base jurídica declarada:** consentimiento del titular y ejercicio de derechos sobre datos propios en ámbito estrictamente personal (RGPD 6.1.a y RGPD 2.2.c), para la gestión patrimonial local y la preparación de información fiscal. Valoración orientativa, no certificación. La base jurídica para datos de terceros contrapartes sigue abierta en la consulta legal CL-01.
- **Estado de la DPIA:** no necesaria en principio para el alcance local y personal, sin perfilado, predicción ni tratamiento a gran escala; valoración orientativa pendiente de confirmación del titular y del asesor por la combinación de fuentes propias (DP-14, RGPD 35).
- **Bloqueo y supresión:** mecanismo de bloqueo y asientos de bloqueo/exportación previstos para la Fase 6 y ligados a H-05 y CL-01; hoy solo existe la baja confirmada de documentos y el registro de auditoría `before`/`after`.

Las medidas orientativas y el mapa del checklist de protección de datos están en `docs/SECURITY.md`; las dudas que la guía no resuelve figuran como consultas legales en `docs/ASSUMPTIONS.md`. Esta declaración no certifica cumplimiento legal.
