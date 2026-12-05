# Arquitectura de PANTHEON

## Objetivo y límites actuales

PANTHEON se diseñará como un sistema multiagente para mundos virtuales persistentes. La Fase 1
proporciona un núcleo de dominio independiente del universo, contratos explícitos, acciones
genéricas y trazabilidad SQLite. La Fase 2 añade un motor ecológico determinista, ciclos
persistentes y un visualizador Godot que solo presenta y controla. No contiene agentes,
orquestación LangGraph, proveedores ni memoria de agentes.

La fantasía será un caso de uso posterior; ningún modelo del núcleo depende de ella.

## Estado de los componentes

| Componente | Responsabilidad | Estado |
| --- | --- | --- |
| `common` | Configuración y diagnóstico del entorno | Implementado |
| `world.models` | Mundos, estados, entidades, eventos y auditoría | Implementado |
| `world.actions` | Acciones discriminadas y ejecutor puro de entidades | Implementado |
| `world.service` | Validación de propuestas, decisiones y ejecuciones | Implementado |
| `world.repository` | Puerto de persistencia propiedad del dominio | Implementado |
| `memory.sqlite` | Adaptador SQLite, migraciones, historial y transacciones | Implementado |
| `agents` | Kami Sama, Naturaleza y Orden | No implementado |
| `orchestration` | Grafos y políticas de coordinación | Reservado; sin LangGraph |
| `providers` | Adaptadores de modelos | Sin proveedor seleccionado |
| `simulation.engine` | Motor ecológico puro y determinista | Implementado |
| `simulation.service` | Ciclos, transacciones e instantáneas | Implementado |
| `simulation.cli` | Puente JSON para Godot y ejecución manual | Implementado |
| `visualization/godot` | Presentación y control; sin autoridad ecológica | Implementado |
| Docker | Ejecución reproducible del diagnóstico | Verificado |
| CI | Calidad, pruebas y contenedor | Workflow preparado |

## Dependencias entre módulos

```text
pantheon.simulation.cli ──► pantheon.simulation.service ──► WorldRepository
                                      │                        ▲
                                      ▼                        │ implementa
                            pantheon.simulation.engine   pantheon.memory.sqlite
                                      │
                                      ▼
                                pantheon.world (modelos)

pantheon.world.service ──────────────────────────────────► WorldRepository
```

- `world` no importa `memory`, SQLite, LangGraph ni SDK de proveedores.
- `WorldService` coordina casos de uso y depende del puerto `WorldRepository`.
- `EntityActionExecutor` es puro: recibe un estado y produce otro estado más eventos.
- `EcosystemEngine` es puro: no conoce persistencia, Godot ni el reloj de pared.
- `SimulationService` usa el mismo `WorldRepository` y persiste cada ciclo como transición
  atómica con su `CycleRecord` y eventos.
- El adaptador SQLite traduce filas a modelos Pydantic y no contiene reglas de aprobación ni
  ecología.
- `common` solo contiene capacidades compartidas de infraestructura.
- `agents` y `orchestration` deberán usar los contratos públicos sin mutar el estado por otra vía.
- Godot no importa Python ni SQLite: invoca el CLI y consume JSON.

## Modelo de cambio y trazabilidad

```text
Propuesta sobre versión N
          │
          ▼
Evaluaciones registradas
          │
          ▼
Decisión final aprobada o rechazada
          │
          ▼
Revalidar mundo, N, evaluaciones, decisión y duplicados
          │
          ▼
Transición pura: estado N → estado N+1 + eventos
          │
          ▼
COMMIT atómico de estado, ejecución, eventos y decisión
```

Una propuesta no contiene métodos de ejecución ni referencias a repositorios. Los contratos
congelan recursivamente colecciones y datos JSON anidados; la conversión a diccionarios/listas
solo ocurre al serializar. Cada ejecución exitosa conserva los snapshots anterior y posterior,
la decisión y los eventos causales. La versión empieza en `0` y las acciones genéricas no
avanzan el ciclo de simulación.

Los ciclos naturales son transiciones distintas de las propuestas: `SimulationService` calcula
el siguiente estado con el motor puro y persiste un `CycleRecord` con `previous_state`,
`resulting_state`, eventos y tiempo lógico. La versión y el ciclo aumentan en uno. Los eventos
del ciclo se enlazan mediante `cycle_id`, que es mutuamente excluyente con la correlación de
propuesta/ejecución.

El detalle de los contratos, reglas y un ejemplo completo está en `docs/domain.md`; la
simulación se documenta en `docs/simulation.md`.

## Acciones implementadas

- Crear una entidad con identificador único.
- Fusionar cambios permitidos en `Entity.attributes`.
- Eliminar una entidad existente del estado actual.

Las tres usan parámetros discriminados y validación Pydantic. El borrado no elimina la
evidencia histórica: la entidad permanece en eventos y snapshots de ejecuciones anteriores.

## Persistencia

`SQLiteWorldRepository` implementa el puerto del dominio sin ORM. El esquema actual se
normaliza en `worlds`, `world_states`, `entities` y `resources`. Las tablas `proposals`,
`evaluations`, `decisions`, `executions` y `world_events` proporcionan auditoría. La migración
2 añade `simulation_cycles` y `world_events.cycle_id` para los ciclos naturales.

Los snapshots JSON de ejecuciones y ciclos son evidencia inmutable. No sustituyen al estado
actual estructurado usado para validar acciones. `PRAGMA user_version` registra la versión del
esquema; las migraciones se ejecutan al abrir el repositorio.

### Integridad y concurrencia

- `BEGIN IMMEDIATE` serializa escritores en una base SQLite.
- `base_world_version` implementa control optimista.
- La actualización `WHERE state_version = expected_version` evita confirmar estados obsoletos.
- `UNIQUE(proposal_id)` impide decisiones y ejecuciones duplicadas.
- Cualquier error revierte el estado, los eventos, la ejecución y el enlace de decisión.
- Las ejecuciones se ordenan por versión resultante para conservar orden causal aunque varias
  marcas UTC sean idénticas.

Esto coordina conexiones a una misma base SQLite; no es consenso distribuido ni escritura
multi-nodo.

## Consulta del historial

`WorldService.get_history(world_id)` devuelve el mundo, estado actual, propuestas,
evaluaciones, decisiones, ejecuciones, ciclos y eventos. Las consultas específicas del
repositorio permiten recuperar entidades y registros individuales.

Todas las consultas del historial comparten un `BEGIN DEFERRED` y, por tanto, un único
snapshot WAL. Los escritores concurrentes no quedan bloqueados innecesariamente y no alteran
la fotografía ya iniciada. Los intentos fallidos de ejecución se revierten y no se persisten
como ejecuciones; esta limitación está registrada en `docs/domain.md`.

## Preparación para fases posteriores

Los futuros agentes deberán producir propuestas y evaluaciones mediante interfaces, nunca
modificar tablas directamente. LangGraph podrá orquestar `WorldService` sin entrar en el
dominio. La selección de proveedores permanece aislada en `providers`.

El motor ecológico actual vive en `pantheon.simulation` y está aislado por una fachada pura.
Una extensión Rust podrá vivir en un crate separado tras evaluar PyO3/maturin; no se han
añadido esas herramientas. Godot consume instantáneas JSON y nunca sustituye al motor como
autoridad del mundo.

## Despliegue y ejecución

El diagnóstico `python -m pantheon` sigue siendo un proceso de corta duración y no inicializa
el repositorio del dominio. El ejemplo `scripts/domain_example.py` ejecuta el flujo completo
en una base temporal. La imagen usa Python 3.11, dependencias bloqueadas, usuario no root,
raíz de solo lectura y volumen para `/app/data`. Un futuro runtime persistente requerirá
healthcheck, ciclo de vida y observabilidad.
