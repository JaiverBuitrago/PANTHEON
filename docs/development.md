# Guía de desarrollo

## Flujo de trabajo

1. Definir un objetivo pequeño y verificable, con criterios de aceptación.
2. Revisar `docs/decisions.md` y respetar las fronteras de `docs/architecture.md`.
3. Crear o actualizar pruebas junto con el cambio.
4. Ejecutar `uv run python scripts/check.py` antes de finalizar.
5. Documentar decisiones relevantes y cualquier desviación de la estructura.
6. Someter decisiones importantes a revisión y aprobación del propietario.

Los agentes de IA que trabajen en el repositorio deben mantener cambios acotados, no incluir
secretos, no publicar código y no modificar configuración global del equipo.

## Entorno reproducible

```console
uv sync --frozen
uv run pantheon
uv run pytest
```

- `.python-version` fija la serie de referencia; `requires-python` declara las series
  compatibles.
- `uv.lock` es obligatorio para instalaciones reproducibles y debe versionarse.
- No editar `uv.lock` manualmente. Para cambiar dependencias, modificar `pyproject.toml`,
  ejecutar `uv lock`, revisar la resolución y repetir todas las pruebas.
- No instalar paquetes globales para necesidades del proyecto.

## Calidad

Ruff se encarga de linting, imports y formato. mypy opera en modo estricto sobre
`src/pantheon`; el código nuevo debe incluir anotaciones completas. pytest separa pruebas
unitarias de integración:

```text
tests/unit/         Reglas aisladas, configuración y contratos
tests/integration/  CLI, persistencia y límites entre componentes
```

Las pruebas deben usar directorios temporales y no depender del archivo `data/pantheon.db`
del desarrollador. No deben contactar APIs externas salvo que se marque y justifique una
prueba específica. La suite predeterminada no requiere red ni credenciales después de la
instalación.

## Configuración y secretos

- `.env.example` documenta variables sin valores sensibles.
- `.env` es local y está ignorado por Git y Docker.
- Los secretos reales no deben aparecer en código, tests, logs, commits ni documentación.
- No seleccionar un proveedor LLM ni añadir sus variables hasta que exista una necesidad.

## Docker

```console
docker compose config
docker compose build app
docker compose run --rm app
```

El contenedor actual no es un servidor. No abrir puertos ni añadir healthchecks mientras no
exista un proceso persistente que los necesite. Conservar únicamente datos deliberadamente
persistentes en volúmenes; no montar `.env` dentro de la imagen.

## Commits y CI

Realizar commits pequeños con la identidad Git ya configurada por el propietario. No crear
remotos ni publicar ramas sin autorización. El workflow `.github/workflows/ci.yml` reproduce
Ruff, formato, mypy, pytest y la ejecución del contenedor en Ubuntu.

## Alcance de la fase actual

La Fase 1 incorpora contratos del mundo, acciones genéricas, trazabilidad y persistencia
SQLite. `docs/domain.md` describe las invariantes y el ejemplo completo. Los cambios del
estado deben pasar por `WorldService`; el dominio no debe importar SQLite, LangGraph ni
proveedores. Las colecciones de los contratos son de solo lectura: las sustituciones deben
validarse con Pydantic y todas las lecturas compuestas del historial deben conservar su
`read_transaction()`.

La creación de Kamis, grafos de orquestación, simulación y reglas ecológicas pertenece a fases
posteriores y requiere nuevos objetivos y criterios de aceptación.
