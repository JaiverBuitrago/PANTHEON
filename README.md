# PANTHEON

PANTHEON será un sistema multiagente de IA para crear, administrar y expandir mundos
virtuales persistentes. La visión inicial contempla tres agentes: **Kami Sama** como
coordinador, **Kami de la Naturaleza** como especialista ecológico y **Kami del Orden**
como evaluador de reglas y coherencia.

> **Estado actual:** incluye infraestructura, un núcleo de dominio auditable con mundos,
> entidades, propuestas, evaluaciones, decisiones, ejecuciones y persistencia SQLite, además
> de un motor ecológico determinista con historial de ciclos y un visualizador Godot. Los
> agentes y la orquestación LangGraph no están implementados.

## Requisitos

- Python 3.11–3.14; el entorno de referencia usa **Python 3.11**.
- [uv](https://docs.astral.sh/uv/) 0.13.8 o una versión compatible.
- Git.
- Docker Desktop o Docker Engine con Compose, únicamente para la ejecución en contenedor.

`uv` puede obtener una versión adecuada de Python si no hay una instalada. Docker no es
necesario para desarrollar, ejecutar las pruebas ni utilizar el comando localmente.

## Instalación local

Desde la raíz del repositorio:

```console
uv sync --frozen
```

Este comando crea `.venv`, instala el paquete en modo editable y aplica `uv.lock`. El grupo
de desarrollo (pytest, Ruff y mypy) se instala de forma predeterminada. Para un despliegue
sin herramientas de desarrollo:

```console
uv sync --frozen --no-dev
```

La configuración tiene valores predeterminados seguros. Para personalizarla en Windows:

```powershell
Copy-Item .env.example .env
```

En macOS o Linux:

```console
cp .env.example .env
```

`.env` está excluido de Git. No se necesitan claves API en esta fase y no deben añadirse
credenciales reales a archivos versionados.

### Activación opcional del entorno

No es necesario activar el entorno si se utiliza `uv run`. Para activarlo manualmente:

```powershell
# PowerShell
.venv\Scripts\Activate.ps1
```

```bat
:: Command Prompt (cmd.exe)
.venv\Scripts\activate.bat
```

```console
# macOS / Linux
source .venv/bin/activate
```

## Ejecución local

```console
uv run pantheon
```

Forma equivalente:

```console
uv run python -m pantheon
```

El proceso crea los directorios de ejecución necesarios, abre la base SQLite y ejecuta
`SELECT 1`. Si todo es correcto, devuelve código 0 y un informe JSON con `status: "ok"`.
El diagnóstico no inicializa el repositorio del dominio ni crea agentes.

### Ejemplo del dominio

Para crear un mundo, proponer y evaluar una entidad, aprobarla, ejecutarla y consultar su
historial en una base temporal:

```console
uv run python scripts/domain_example.py
```

El flujo no utiliza IA. Los contratos, reglas de concurrencia y un ejemplo con base
persistente están documentados en [Dominio y trazabilidad](docs/domain.md).

## Simulación ecológica

El motor determinista se ejecuta sin interfaz gráfica mediante el puente JSON:

```console
# Crear un mundo con el escenario Green Valley
uv run python -m pantheon.simulation.cli --db data/pantheon.db init

# Avanzar diez ciclos (sustituya <uuid> por el world_id devuelto)
uv run python -m pantheon.simulation.cli --db data/pantheon.db run --world-id <uuid> --cycles 10

# Consultar la instantánea actual
uv run python -m pantheon.simulation.cli --db data/pantheon.db snapshot --world-id <uuid>
```

El motor es puro y determinista, persiste cada ciclo de forma atómica a través del mismo
`WorldRepository` de la Fase 1 y mantiene poblaciones agregadas o individuos según la
configuración. Las reglas, el contrato de instantánea, los benchmarks y las limitaciones
están en [Simulación y visualizador](docs/simulation.md).

### Visualizador Godot

`visualization/godot/` contiene un proyecto Godot 4.3 que dibuja el mundo con primitivas y
controla la simulación mediante el puente CLI. Godot no accede a SQLite ni decide ecología.
Requiere Godot instalado; consulte [Simulación y visualizador](docs/simulation.md) para los
detalles y las variables `PANTHEON_PYTHON` y `PANTHEON_DB`.

## Ejecución con Docker

Con el daemon de Docker en ejecución:

```console
docker compose build app
docker compose run --rm app
```

También puede iniciarse el servicio definido en Compose:

```console
docker compose up --build app
```

El servicio actual es una comprobación de corta duración y termina después de mostrar el
informe; por eso no tiene healthcheck ni reinicio automático. La imagen se ejecuta como
usuario no root y con el sistema de archivos raíz en solo lectura. El volumen
`pantheon-data` conserva la base SQLite entre ejecuciones.

Compose lee automáticamente `.env` para las variables sustituibles, pero también funciona
sin ese archivo. Dentro del contenedor los datos se almacenan siempre en `/app/data`.

## Pruebas y calidad

```console
# Pruebas unitarias y de integración
uv run pytest

# Linting
uv run ruff check .

# Comprobación de formato
uv run ruff format --check .

# Formateo, cuando se desee aplicar cambios
uv run ruff format .

# Tipado estático
uv run mypy src/pantheon

# Todas las verificaciones, en el mismo orden que CI
uv run python scripts/check.py
```

CI ejecuta las mismas comprobaciones y después construye y ejecuta el contenedor. Las
pruebas no contactan proveedores externos ni necesitan credenciales.

## Configuración

| Variable | Valor predeterminado | Propósito |
| --- | --- | --- |
| `PANTHEON_ENV` | `development` | `development`, `test` o `production` |
| `PANTHEON_LOG_LEVEL` | `INFO` | Nivel de logging de la aplicación |
| `PANTHEON_DATA_DIR` | `data` | Directorio local de datos |
| `PANTHEON_LOG_DIR` | `logs` | Directorio reservado para logs |
| `PANTHEON_SQLITE_PATH` | `data/pantheon.db` | Archivo de persistencia SQLite inicial |

Las rutas relativas se resuelven desde el directorio de trabajo del proceso. Las variables
exportadas tienen prioridad sobre las definidas en `.env`.

## Estructura

```text
pantheon/
├── .github/workflows/       # CI de calidad y contenedor
├── config/                  # Configuración declarativa futura
├── data/                    # Datos locales ignorados; se añade para SQLite
├── docs/                    # Arquitectura, desarrollo, decisiones y roadmap
├── experiments/             # Experimentos aislados y reproducibles
├── infrastructure/docker/   # Documentación de contenedores
├── logs/                    # Logs locales ignorados
├── scripts/                 # Utilidades de desarrollo multiplataforma
├── src/pantheon/
│   ├── agents/              # Reservado; sin agentes implementados
│   ├── common/              # Configuración y diagnóstico de infraestructura
│   ├── memory/              # Adaptador SQLite del puerto del dominio
│   ├── orchestration/       # Reservado para LangGraph
│   ├── providers/           # Reservado; sin proveedores configurados
│   ├── simulation/          # Motor ecológico, servicio, escenario y puente JSON
│   └── world/               # Modelos, acciones, servicio y puerto de persistencia
├── tests/
│   ├── integration/
│   └── unit/
├── visualization/godot/     # Proyecto Godot; presentación y control, sin autoridad
├── compose.yaml
├── Dockerfile
├── pyproject.toml
└── uv.lock
```

Se añadió `data/` a la estructura propuesta para separar la persistencia local del código y
poder ignorarla en Git y Docker. `infrastructure/docker/` contiene documentación en lugar de
duplicar los archivos raíz que Docker y Compose esperan por convención.

## Documentación

- [Arquitectura](docs/architecture.md)
- [Dominio y trazabilidad](docs/domain.md)
- [Simulación y visualizador](docs/simulation.md)
- [Guía de desarrollo](docs/development.md)
- [Decisiones técnicas](docs/decisions.md)
- [Roadmap](docs/roadmap.md)

## Solución de problemas

- **`docker compose` no puede conectar con el daemon:** inicie Docker Desktop y espere a que
  el motor esté disponible. La ejecución local con `uv` no depende de Docker.
- **Python no coincide con `.python-version`:** ejecute `uv python pin 3.11` y repita
  `uv sync --frozen`; no cambie instalaciones globales manualmente.
- **PowerShell bloquea la activación:** use `uv run`, que no requiere modificar políticas de
  ejecución ni activar `.venv`.
