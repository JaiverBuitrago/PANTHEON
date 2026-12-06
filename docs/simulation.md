# Simulación ecológica y visualizador

Esta fase incorpora un laboratorio ecológico determinista y persistente. No incluye Kamis,
LLM, LangGraph, economía, combate ni infraestructura distribuida. El motor vive en Python y
Godot solo presenta y controla la simulación.

## Límites de responsabilidad

```text
Godot (presentación)  →  CLI JSON (puente)  →  SimulationService  →  WorldRepository
                                                    ↓
                                             EcosystemEngine (puro)
```

- `EcosystemEngine` no conoce SQLite, Godot ni el reloj de pared. Recibe un `WorldState`, un
  `SimulationScenario`, el identificador del ciclo y una marca de tiempo lógica.
- `SimulationService` abre transacciones, valida versiones y persiste el ciclo mediante el
  puerto `WorldRepository` de la Fase 1. No existe una vía de escritura alternativa.
- `pantheon.simulation.cli` es un proceso corto que imprime un único documento JSON. Godot lo
  invoca con `OS.execute`; no hay API, WebSocket ni servidor.
- Godot nunca lee SQLite ni decide reglas ecológicas. Si el puente falla, la interfaz muestra
  el error y conserva la última instantánea válida.

## Determinismo

- Los identificadores se derivan con `uuid5` y el espacio `SIMULATION_NAMESPACE`. Por defecto,
  `world_id` es `uuid5(NAMESPACE_OID, f"{scenario_id}:{seed}")`; repetir el mismo escenario y
  la misma secuencia en bases independientes produce los mismos identificadores y estados. Se
  puede indicar un `world_id` explícito o solicitar aleatoriedad con `random_id` / `--random-id`.
- El tiempo lógico parte de `2000-01-01T00:00:00Z` y avanza
  `cycle_duration_seconds * cycle`. No depende de `datetime.now()`.
- Cada especie y ciclo usan un generador derivado de
  `sha256(f"{seed}:{cycle}:{label}")`, de modo que el orden de ejecución no introduce azar
  compartido.
- El motor carga primero todas las regiones y después poblaciones e individuos. Las colecciones
  se ordenan por identificador antes de simular, por lo que recargar el estado desde SQLite no
  altera el resultado. Una referencia a una región o especie inexistente se rechaza explícitamente.

## Representación híbrida

- **Poblaciones agregadas:** plantas y animales comunes se guardan como una entidad
  `population` por especie y región, con `count`, `biomass`, `energy` y `age`.
- **Individuos:** cuando una población animal cae por debajo de `individualize_below`, se
  convierte en entidades `individual` con energía, salud, edad, posición y
  `population_id`. La población agregada se reduce o elimina según corresponda.
- **Asentamientos:** `settlement` es una entidad persistente mínima; no hay simulación social.
- La configuración `max_individuals` y `initial_individuals` limita y permite sembrar
  individuos. El objetivo es observabilidad, no una simulación agente.

## Reglas ecológicas

Cada ciclo ejecuta, en orden determinista:

1. Reposición de agua por región y regeneración de biomasa vegetal con capacidad de carga,
   factor hídrico y banco de semillas.
2. Alimentación agregada: herbívoros consumen plantas de su región; depredadores consumen
   poblaciones de herbívoros. La energía refleja la satisfacción de la demanda.
3. Alimentación de individuos con las mismas restricciones de recursos.
4. Mortalidad natural, inanición, vejez, reproducción y límite de capacidad de carga.
5. Envejecimiento y muerte de individuos; posible individualización de poblaciones pequeñas.
6. Agregación de recursos totales, estadísticas y eventos de auditoría.

Los eventos incluyen `population.births`, `population.deaths`, `population.predation`,
`population.extinct`, `population.individualized`, `individual.died` y `cycle.completed`.

Los atributos regionales `vegetation` y `wildlife`, los recursos globales y las estadísticas se
derivan de la misma colección final de entidades, también en el ciclo 0. `total_population` y
`total_fauna` cuentan únicamente fauna agregada e individual; la biomasa vegetal se informa por
separado en `total_vegetation` y nunca se suma como si fueran animales.

## Escenario predeterminado

`default_scenario(seed=2026)` define cuatro regiones (North Forest, South Grassland, Mirror
Lake y East Plains), tres especies (`grass`, `deer`, `wolf`) y el asentamiento Haven. La
vegetación se modela como biomasa de una única especie vegetal; las fases posteriores pueden
ampliar el contrato.

## Uso del puente

Todos los comandos escriben JSON en `stdout` y los errores en `stderr`.

```console
# Crear un mundo y obtener su instantánea inicial
uv run python -m pantheon.simulation.cli --db data/pantheon.db init

# Avanzar un ciclo
uv run python -m pantheon.simulation.cli --db data/pantheon.db step --world-id <uuid>

# Avanzar varios ciclos
uv run python -m pantheon.simulation.cli --db data/pantheon.db run --world-id <uuid> --cycles 10

# Consultar instantánea, estadísticas, escenario o mundos
uv run python -m pantheon.simulation.cli --db data/pantheon.db snapshot --world-id <uuid>
uv run python -m pantheon.simulation.cli --db data/pantheon.db stats --world-id <uuid>
uv run python -m pantheon.simulation.cli --db data/pantheon.db scenario --world-id <uuid>
uv run python -m pantheon.simulation.cli --db data/pantheon.db list
```

`init` y `reset` aceptan `--name`, `--seed` y `--scenario-file`, además de `--world-id` o
`--random-id` (mutuamente excluyentes). Sin esas opciones, la identidad es determinista; para
crear otro mundo con el mismo escenario y semilla en una base que ya lo contiene hay que indicar
otro `--world-id` o usar `--random-id`. `reset` crea un mundo nuevo y conserva el anterior; no
borra historia. El botón Reset de Godot solicita explícitamente `--random-id`.

La instantánea contiene `world`, `scenario`, `state`, `statistics`, `regions`, `populations`,
`individuals`, `settlements`, `events` y `last_cycle`. Se construye dentro de una única
`read_transaction()` para no mezclar versiones.

## Visualizador Godot

El proyecto está en `visualization/godot/` y usa Godot 4.3 con renderizador de compatibilidad.
No requiere recursos externos: el terreno, el agua, la vegetación, los animales y el
asentamiento se dibujan con primitivas y colores del escenario.

Requisitos:

- Godot 4.3 o compatible instalado y disponible en `PATH`, o una ruta indicada al abrirlo.
- El entorno Python del proyecto con `pantheon` instalado (`uv sync --frozen`).
- Opcionalmente `PANTHEON_PYTHON` con la ruta al intérprete y `PANTHEON_DB` con la base a usar.

Abrir `visualization/godot/project.godot` con el editor o ejecutar:

```console
godot --path visualization/godot
```

La interfaz permite iniciar o pausar la simulación, avanzar un ciclo, ejecutar diez, cambiar
la velocidad, reiniciar el escenario y seleccionar regiones, poblaciones o individuos. El
panel muestra ciclo, versión, especies, fauna agregada e individual, vegetación, agua,
nacimientos, muertes, depredación, extinciones y eventos.

La sesión guarda el `world_id` en `user://pantheon_session.cfg`. Si la base no existe o el
mundo guardado ya no está, se crea un mundo nuevo.

## Pruebas

- `tests/unit/test_simulation_engine.py`: determinismo, carga independiente del orden, recursos,
  alimentación, reproducción, capacidad de carga, extinción e individualización.
- `tests/integration/test_simulation_workflow.py`: persistencia, equivalencia exacta con el motor
  en memoria, hashes de mundos independientes, invariantes de métricas, historial, reapertura,
  rollback, concurrencia, instantánea y puente CLI.

## Rendimiento medido

Los resultados completos están en `docs/benchmarks/`. Entorno de referencia: Windows 10,
Python 3.11.4, Intel64, 16 CPU lógicas. `engine` mide solo el motor puro; `persistence`
incluye la transacción SQLite y el guardado del ciclo.

| Escala | Regiones | Ciclos | Modo | Media | p95 | Total |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| small | 4 | 100 | engine | 13.55 ms | 17.09 ms | 1.35 s |
| small | 4 | 100 | persistence | 23.19 ms | 24.33 ms | 2.32 s |
| small | 4 | 1 000 | engine | 11.25 ms | 13.38 ms | 11.25 s |
| small | 4 | 1 000 | persistence | 19.94 ms | 21.19 ms | 19.94 s |
| small | 4 | 10 000 | engine | 10.66 ms | 11.72 ms | 106.65 s |
| medium | 16 | 100 | engine | 41.69 ms | 69.40 ms | 4.17 s |
| medium | 16 | 100 | persistence | 64.00 ms | 93.72 ms | 6.40 s |
| large | 64 | 100 | engine | 149.40 ms | 253.95 ms | 14.94 s |
| large | 64 | 100 | persistence | 229.63 ms | 298.99 ms | 22.96 s |

Reproducir:

```console
uv run python scripts/benchmark_simulation.py --scale small --cycles 100 1000 --mode both
uv run python scripts/benchmark_simulation.py --scale medium --cycles 100 --mode both
uv run python scripts/benchmark_simulation.py --scale large --cycles 100 --mode both
```

El coste crece con el número de regiones, poblaciones e individuos, no con el número de ciclos
acumulados. La base de datos conserva todos los ciclos; las consultas de la instantánea solo
leen el estado actual y el último ciclo.

## Limitaciones

- Una sola especie vegetal por escenario.
- Reglas ecológicas deliberadamente simples; no hay clima, estaciones, enfermedades ni
  migraciones.
- El crecimiento de la base es lineal con los ciclos porque la historia es auditable.
- SQLite es de un solo nodo; no hay consenso distribuido.
- Godot no se distribuye con el repositorio: es una dependencia externa de presentación.
