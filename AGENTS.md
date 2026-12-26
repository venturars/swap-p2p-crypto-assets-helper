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

Las fases se ejecutan en orden y cada una entrega un resultado verificable antes de pasar a la siguiente. El código se organiza en `src/crypto_manager/` con cadena UI → servicios/repositorios → modelos/base de datos e integraciones aisladas (`banking/`, `blockchain/`), con `src/crypto_manager/ui/dashboard.ipynb` como raíz de composición. Además, `src/crypto_manager/ui/wallet_explorer.ipynb` es un cuaderno de consulta por cartera sobre la base local: su carga solo lee la base, y su botón «Sincronizar cartera» consulta el RPC de la red de la cartera seleccionada y guarda sus movimientos. La raíz de composición de las operaciones sigue siendo el tablero. Los datos reales y `.env` permanecen en local y no se versionan. JupyterLab se arranca solo en `127.0.0.1` con token o contraseña.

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
