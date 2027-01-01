# swap-p2p-crypto-assets-helper

Aplicación local para gestionar activos fiat euro y criptoactivos personales (Revolut España, efectivo y redes EVM), justificantes y fiscalidad orientativa del IRPF español.

Objetivo, alcance y principios: [docs/CONSTITUTION.md](docs/CONSTITUTION.md).

## Documentos

| Documento                                                  | Qué responde                                                                                                        |
| ---------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| [README.md](README.md)                                     | Requisitos, arranque local, estructura y estado de las fases.                                                       |
| [docs/CONSTITUTION.md](docs/CONSTITUTION.md)               | Objetivo, alcance, principios y declaración de datos personales.                                                    |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)               | Capas, invariantes de frontera, flujos de datos, decisiones y verificación de fronteras.                            |
| [docs/ERD.md](docs/ERD.md)                                 | Entidades, columnas, tipos Decimal, índices, FKs, constraints únicas y finalidad de datos personales.                       |
| [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) | Fases 1 a 6, entregables, criterios de aceptación, tests y orden de implementación.                                 |
| [docs/SECURITY.md](docs/SECURITY.md)                       | Seguridad local, Jupyter en loopback, documentos, secretos, borrado, respaldos y criterio RGPD/LOPDGDD orientativo. |
| [docs/ai-act.md](docs/ai-act.md)                           | Clasificación orientativa frente al Reglamento de IA y sus huecos.                                                  |
| [docs/dpia.md](docs/dpia.md)                               | Evaluación de impacto orientativa en protección de datos: tratamiento, riesgos, medidas y revisión.                 |
| [docs/system-card.md](docs/system-card.md)                 | Ficha del sistema: descripción, uso previsto, datos, limitaciones y huecos.                                         |
| [docs/tree.md](docs/tree.md)                               | Estructura del proyecto.                                                                                            |
| [docs/status.md](docs/status.md)                           | Estado de las fases.                                                                                                |

## Comandos

- Lint: `uv run ruff check .`
- Formato: `uv run ruff format --check .`
- Tests: `uv run pytest`
- Instalar: `uv sync`

La verificación de fronteras de capas vive en `docs/ARCHITECTURE.md` (`uv run lint-imports`).

## Cómo se trabaja

Las fases se ejecutan en orden y cada una entrega un resultado verificable antes de pasar a la siguiente. El código se organiza en `src/crypto_manager/` con cadena UI → servicios/repositorios → modelos/base de datos e integraciones aisladas (`banking/`, `blockchain/`), con los cuadernos de `src/crypto_manager/ui/` como raíz de composición. Los cuadernos son la interfaz interactiva: delegan el cálculo en los servicios, no acceden a modelos ORM ni a Web3, y desde ellos se pueden lanzar sincronizaciones de solo lectura contra los RPC configurados, sin firma ni envío de transacciones. Los datos reales y `.env` permanecen en local y no se versionan. JupyterLab se arranca solo en `127.0.0.1` con token o contraseña.

### Criterio de pruebas

Una aserción es significativa cuando comprueba comportamiento observable: el valor devuelto, la estructura renderizada con su tipo, el estado persistido o el error esperado. Es frágil cuando se acopla a detalles incidentales de la representación, que no se fijan:

- El valor del `model_id` de Jupyter en las salidas de los cuadernos. `tests/cuaderno_helpers.py` centraliza la lectura de los `.ipynb` versionados y exige que la salida del arranque sea un `execute_result` con la vista del widget y un `model_id` no vacío. La comprobación única parametrizada sobre las siete raíces de composición vive en `tests/test_cuadernos_sin_cambio.py`, y los ficheros de módulo del explorador usan el mismo helper para sus comprobaciones propias (celda de arranque, celdas sin credenciales ni red, tema y texto). Antes se copiaba un identificador literal, se comprobaba `execution_count` y se pedían salidas vacías.
- El `execution_count` de las celdas y la vacuidad de las salidas versionadas: los cuadernos proceden de ejecuciones locales y las pruebas aceptan ese estado.
- Literales de CSS o HTML de otro módulo. Las pruebas del registro y del explorador de carteras comparan el bloque de estilo con `theme.style_tag().value` en lugar de repetir el HTML.
- El orden interno de widgets cuando el orden no es lo comprobado.

Una literal es válida cuando es el contrato del módulo probado: `tests/test_theme.py` comprueba las clases `cm-*` y sus reglas CSS porque ese es el compromiso propio del tema.

Las salidas de cuadernos versionadas no contienen datos personales ni credenciales: no hay prueba que lo compruebe, se revisa al versionar los cuadernos.

### Selección de tests

Los marcadores `ui` y `cuadernos`, registrados en `pyproject.toml`, cubren los tests de la capa de presentación y los que leen los `.ipynb` versionados. Si el cambio se acota a la presentación de un módulo, basta la selección: `uv run pytest tests/<fichero>` para un fichero, `uv run pytest -m ui` para la capa de presentación y `uv run pytest -m cuadernos` para los cuadernos. Los tests de servicios y modelos no llevan marcador y se seleccionan por fichero. Los ficheros mixtos que comprueban servicio y presentación en el mismo módulo (`tests/test_network_catalog.py`, `tests/test_bank_summary.py`, `tests/test_wallet_report.py`) tampoco lo llevan: `-m ui` no los alcanza y la selección es por fichero.

La suite completa se exige cuando el cambio toca el esquema, las migraciones, los servicios compartidos, el tema, `config` o `database`, o cruza varios módulos, y siempre antes de fusionar. «Comandos» sigue lanzando la suite completa con `uv run pytest`.

## Idioma

La documentación, los comentarios del código y las respuestas van en español declarativo y concreto. Los commits siguen el formato conventional commit en inglés.

## Referencias de dependencias

<!-- delivery-workflow:context7 -->

- sqlalchemy
- alembic
- pydantic
- pydantic-settings
- python-dotenv
- pandas
- web3
- openpyxl
- ipywidgets
- jupyterlab
- ipykernel
- requests
- tzdata
- pytest
- pytest-cov
- import-linter
- ruff
- pycryptodome

<!-- /delivery-workflow:context7 -->

<!-- delivery-workflow:docs-precedencia -->
## Precedencia de documentación

Toda dependencia indexada en el RAG local se consulta en `docs-rag`, el MCP de este proyecto. `context7` respalda lo que el índice no cubra.

Para una pregunta sobre la documentación del propio proyecto, primero `query_docs` con el paquete `project:<nombre del repositorio>` y después se lee del fichero `source` el rango de `lines` que devuelve.

Quien consulte `context7` con `docs-rag` activo dice en su respuesta qué paquete consultó y por qué: no está indexado, la versión indexada es distinta a la del proyecto o no tiene documentación descargable. Si el motivo es que el índice está desactualizado, recomienda lanzar `/setup-docs-rag`, cuyo `apply` solo indexa lo que cambió.
<!-- /delivery-workflow:docs-precedencia -->
