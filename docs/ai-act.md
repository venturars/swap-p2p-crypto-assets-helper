<!-- setup-compliance sha256=ed337a442503d9d7fcfff62359ca7d995c3e908d029bed85f1f522cd2e786b32 -->
# Clasificación según el AI Act

Reglamento (UE) 2024/1689, CELEX 32024R1689. Fecha: 2026-12-25.

## Sistema evaluado

- **Descripción:** aplicación local para gestionar activos fiat euro y criptoactivos personales, conservar justificantes y preparar información fiscal orientativa del IRPF español para revisión de un profesional cualificado. Registra, consulta, corrige, concilia y calcula con `Decimal` y reglas deterministas; no incorpora un modelo propio ni de tercero que infiera salidas a partir de entradas.
- **Rol de la persona responsable:** no hay proveedor ni responsable del despliegue de un sistema de IA en el sentido del Reglamento. El titular persona física decide la finalidad y los medios del tratamiento local de sus datos.

Fuente: docs/CONSTITUTION.md, secciones «Objetivo», «Alcance» y «Datos personales»; README.md; entrevista (2026-12-25)

> **Hueco:** si en fases futuras se incorpora un modelo (propio o de tercero) que infiera predicciones, recomendaciones o decisiones, habrá que identificar quién es proveedor y quién responsable del despliegue y repetir la clasificación.

## Categoría propuesta

- **Categoría:** riesgo mínimo (propuesta confirmada por el titular el 2026-12-25; el AI Act puede no aplicar al no existir sistema de IA).
- **Motivo:** no hay modelo que infiera salidas ni se toman decisiones automatizadas sobre personas físicas; no encajan las prácticas prohibidas, el alto riesgo por producto o ámbito, ni las obligaciones de transparencia del Reglamento.
- **Artículos y anexos:** Reglamento (UE) 2024/1689, arts. 3.1, 5, 6.1, 6.2 y 50; anexos I y III (ausencia de coincidencia en los pasos 1 a 5).

Fuente: entrevista (2026-12-25); docs/CONSTITUTION.md, sección «Objetivo»; docs/SECURITY.md

## Recorrido de la clasificación

| Paso | Pregunta | Respuesta | Artículo |
| --- | --- | --- | --- |
| 1 | Prácticas prohibidas | No: sin técnicas manipuladoras, puntuación ciudadana, evaluación de riesgo delictivo, bases de reconocimiento facial, inferencia de emociones ni categorización biométrica sobre personas | art. 5 |
| 2 | Producto del anexo I | No: software local de gestión patrimonial personal, no componente de seguridad de un producto sujeto a evaluación de conformidad de tercero | art. 6.1, anexo I |
| 3 | Ámbito del anexo III | No: sin biometría, infraestructuras críticas, educación, empleo, acceso a servicios esenciales, garantía del cumplimiento del Derecho, migración ni administración de justicia | art. 6.2, anexo III |
| 4 | Excepciones | No aplica: el paso 3 no dio alto riesgo | art. 6.3 y 6.4 |
| 5 | Transparencia | No: no interactúa con personas mediante IA, no genera contenido sintético, no reconoce emociones ni categoriza por datos biométricos | art. 50 |

Fuente: entrevista (2026-12-25); docs/CONSTITUTION.md, sección «Alcance»; docs/SECURITY.md

> **Hueco:** ninguno para el alcance actual; la clasificación es una propuesta orientativa y debe revisarse si cambia el sistema.

## Obligaciones asociadas

A la categoría de riesgo mínimo el Reglamento no asocia obligaciones específicas, más allá de la alfabetización en IA y los códigos de conducta voluntarios. El titular confirmó la clasificación el 2026-12-25. Este documento no afirma que el proyecto cumpla la norma; el tratamiento de datos personales se describe por separado en `dpia.md`.

Fuente: entrevista (2026-12-25); Reglamento (UE) 2024/1689, ausencia de coincidencia en los pasos 1 a 5

## Siguiente revisión

Cualquier incorporación de un modelo de IA, de inferencia sobre datos personales, de interacción conversacional o de decisiones automatizadas sobre personas obliga a repetir el recorrido de clasificación y a revisar los roles de proveedor y responsable del despliegue.

Fuente: entrevista (2026-12-25)

Documento orientativo: no certifica cumplimiento ni es asesoramiento jurídico.
