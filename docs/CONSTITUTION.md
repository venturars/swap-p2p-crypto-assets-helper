# Constitución

## Objetivo

Ofrecer al titular una herramienta local para consolidar sus activos EUR/USDC (Revolut España, efectivo, Base y Polygon PoS), conservar justificantes y preparar la información fiscal del IRPF español para revisión de un profesional cualificado, con coste recurrente €0 y sin ceder la custodia de los datos.

## Alcance

**Entra**

- Registro, importación manual y conciliación de movimientos bancarios, de efectivo y on-chain de titularidad propia.
- Almacenamiento local de justificantes y metadatos con hash e inmutabilidad de los originales.
- Registro de operaciones, valoración en euros, cálculo orientativo de lotes FIFO y eventos de ganancias o pérdidas patrimoniales del IRPF.
- Verificación automática de fronteras de capas, pruebas y documentación técnica.

**Queda fuera**

- Acceso automatizado a cuentas bancarias, credenciales bancarias y Open Banking.
- Envío de transacciones, firma de mensajes o custodia de claves privadas.
- Presentación de declaraciones, modelos informativos (172, 173, 721) o asesoramiento fiscal vinculante.
- Servicios de pago, bases de datos hosted, almacenamiento cloud y envío de datos a IA externa.

## Principios

- Todo dato y ejecución permanece en el equipo del titular; las dependencias y los RPC usados son de código abierto o públicos y no generan suscripción (ver `docs/ZERO-COST-AUDIT.md`).
- Los importes y cantidades se representan con `Decimal`; está prohibido `float` en datos financieros.
- Los registros financieros originales no se editan ni se borran: las correcciones crean asientos nuevos enlazados y `audit_log` es de solo inserción.
- El borrado de ficheros y el bloqueo de datos personales exigen confirmación explícita del titular.
- El dominio no contiene entrada/salida ni frameworks, y las integraciones externas quedan aisladas tras puertos y son de solo lectura.
- La documentación y los comentarios del código no citan números de issues ni URLs del forge, y se escriben en español declarativo y concreto.
- Los cuadernos, los logs y el repositorio no contienen secretos, IBAN completos ni claves privadas.
- La fiscalidad se calcula como información para revisión profesional; la aplicación no sustituye al asesor cualificado.

## Datos personales

- **Rol en el tratamiento:** responsable (el titular persona física decide la finalidad y los medios del tratamiento local).
- **Interesados:** el titular del proyecto y las contrapartes que aparezcan en sus operaciones personales y justificantes. No se prevén menores de 14 años; si los hubiera, se bloquea su registro hasta revisión (H-05).
- **Categorías especiales:** no. No se recogen datos de salud, origen étnico o racial, opiniones políticas, convicciones religiosas o filosóficas, afiliación sindical, datos genéticos o biométricos, vida u orientación sexual.
- **Estado de la DPIA:** no necesaria en principio para el alcance local y personal, sin perfilado, predicción ni tratamiento a gran escala; valoración orientativa pendiente de confirmación del titular y del asesor por la combinación de fuentes propias (DP-14, RGPD 35).

Las medidas orientativas y el mapa del checklist de protección de datos están en `docs/SECURITY.md`; las dudas que la guía no resuelve figuran como consultas legales en `docs/ASSUMPTIONS.md`. Esta declaración no certifica cumplimiento legal.
