# Registro de decisiones técnicas

Las decisiones se registran en formato ADR simplificado. Fecha inicial: 2026-12-04.

## ADR-001: Python 3.11 como referencia

- **Estado:** aceptada.
- **Decisión:** usar Python 3.11 en `.python-version` y Docker, declarando compatibilidad
  con Python 3.11–3.14.
- **Motivo:** aprovechar una versión ya instalada y mantener una base ampliamente compatible
  con LangGraph, Pydantic y herramientas de calidad. No es necesario reinstalar Python 3.14.
- **Consecuencias:** CI y contribuciones deben respetar la sintaxis mínima de Python 3.11.

## ADR-002: uv y archivo de bloqueo

- **Estado:** aceptada.
- **Decisión:** gestionar Python, `.venv` y dependencias con uv; versionar `uv.lock` y usar
  `--frozen` en instalaciones reproducibles.
- **Motivo:** resolución rápida, grupos de desarrollo y comportamiento consistente entre
  Windows, CI y Docker.
- **Consecuencias:** `pyproject.toml` es la fuente declarativa; no se edita el lock a mano.

## ADR-003: paquete con diseño `src` y Hatchling

- **Estado:** aceptada.
- **Decisión:** empaquetar `src/pantheon` con Hatchling e instalar el proyecto en modo
  editable durante el desarrollo.
- **Motivo:** evitar importaciones accidentales desde el directorio de trabajo y probar el
  paquete tal como se instala. Hatchling es un backend PEP 517 estable e independiente del
  runtime.
- **Consecuencias:** los módulos ejecutables pertenecen a `src`, no a la raíz.

## ADR-004: LangGraph disponible, sin orquestación implementada

- **Estado:** aceptada.
- **Decisión:** fijar LangGraph 1.x como dependencia prevista, sin crear grafos ni Kamis en
  esta fase.
- **Motivo:** validar compatibilidad de dependencias y dejar preparada la tecnología elegida
  sin anticipar diseño del dominio.
- **Consecuencias:** las pruebas actuales no certifican comportamiento multiagente.

## ADR-005: Pydantic y configuración por entorno

- **Estado:** aceptada.
- **Decisión:** validar configuración con Pydantic y cargar `.env` mediante python-dotenv.
  No añadir `pydantic-settings` por ahora.
- **Motivo:** cubrir la necesidad actual con las dependencias propuestas y mantener explícita
  la precedencia entre entorno exportado y archivo local.
- **Consecuencias:** una futura configuración más compleja puede revisar esta decisión.

## ADR-006: SQLite sin servicios adicionales

- **Estado:** aceptada.
- **Decisión:** usar `sqlite3` de la biblioteca estándar y un archivo bajo `data/`; no añadir
  ORM, PostgreSQL, Redis, Kafka ni otros servicios.
- **Motivo:** persistencia local suficiente para la fase inicial y mínima carga operativa.
- **Consecuencias:** esquema, migraciones y concurrencia están pendientes de diseño.

## ADR-007: mypy para tipado estático

- **Estado:** aceptada.
- **Decisión:** seleccionar mypy en modo estricto, con su plugin de Pydantic.
- **Motivo:** integración directa con Python y Pydantic, configuración declarativa en
  `pyproject.toml` y ejecución sencilla mediante uv.
- **Consecuencias:** no se configura pyright simultáneamente, evitando herramientas
  redundantes.

## ADR-008: contenedor de diagnóstico sin healthcheck

- **Estado:** aceptada.
- **Decisión:** ejecutar un proceso de corta duración como usuario no root, con raíz de solo
  lectura y volumen para SQLite; no definir healthcheck ni reinicio.
- **Motivo:** no hay un servicio persistente cuya disponibilidad deba sondearse.
- **Consecuencias:** el healthcheck se reconsiderará cuando exista un runtime de larga
  duración. El criterio actual de éxito es código de salida 0 e informe JSON válido.

## ADR-009: extensión Rust detrás de una fachada futura

- **Estado:** aceptada como dirección arquitectónica.
- **Decisión:** aislar el motor detrás de `pantheon.simulation` y evaluar posteriormente un
  crate separado con PyO3/maturin.
- **Motivo:** permitir optimización en Rust sin acoplar agentes ni reorganizar el proyecto.
- **Consecuencias:** no se instalan herramientas Rust ni dependencias de binding en esta fase.

## ADR-010: directorio `data` y Docker en la raíz

- **Estado:** aceptada.
- **Decisión:** añadir `data/` a la estructura propuesta y conservar `Dockerfile` y
  `compose.yaml` en la raíz; `infrastructure/docker/` contiene documentación.
- **Motivo:** separar datos generados y utilizar las convenciones nativas de Docker/Compose
  sin duplicar archivos.
- **Consecuencias:** los datos y logs locales se excluyen de Git y del contexto Docker.

## ADR-011: contratos Pydantic estrictos y UTC

- **Estado:** aceptada.
- **Decisión:** usar modelos inmutables por asignación, `extra="forbid"`, UUID y fechas
  conscientes de zona horaria normalizadas a UTC. Los puntos de extensión usan `JsonValue`.
- **Motivo:** validar límites explícitos sin depender de un universo concreto ni convertir
  entidades y eventos en descripciones libres.
- **Consecuencias:** las fechas naive se rechazan. Las nuevas acciones producen modelos
  nuevos en lugar de mutar propuestas o snapshots.

## ADR-012: acciones como unión discriminada

- **Estado:** aceptada.
- **Decisión:** representar `ActionProposal.action` como unión de `entity.create`,
  `entity.update_attributes` y `entity.delete`, en lugar de un tipo más un diccionario sin
  esquema. La creación usa `EntityDraft` sin mundo ni timestamps de ejecución.
- **Motivo:** validar parámetros estructuralmente al recibir la propuesta y mantener un
  ejecutor controlado y puro.
- **Consecuencias:** añadir una acción requiere un contrato explícito y su implementación.
  Las acciones genéricas incrementan la versión, pero no el ciclo.

## ADR-013: una decisión final y evaluaciones completas

- **Estado:** aceptada.
- **Decisión:** permitir una única decisión final por propuesta. Toda decisión debe incluir
  todas las evaluaciones registradas; una aprobación exige que todas tengan resultado `pass`.
  No se admiten evaluaciones posteriores a la decisión.
- **Motivo:** evitar aprobaciones que omitan evaluaciones desfavorables y mantener un flujo
  pequeño y auditable.
- **Consecuencias:** una reconsideración requerirá una propuesta nueva. Los sistemas de
  votación o consenso más complejos quedan fuera de esta fase.

## ADR-014: puerto del dominio y SQLite normalizado

- **Estado:** aceptada; completa ADR-006.
- **Decisión:** definir `WorldRepository` en `world` e implementar `SQLiteWorldRepository`
  en `memory`, sin ORM. Normalizar el estado actual y guardar snapshots JSON solamente como
  evidencia de ejecuciones. Versionar el esquema con `PRAGMA user_version`.
- **Motivo:** separar dominio y almacenamiento, permitir sustituir SQLite y conservar
  snapshots inmutables sin consultar el estado actual como un JSON monolítico.
- **Consecuencias:** el adaptador se encarga del mapeo. Las migraciones se ejecutan al abrir
  la conexión y deberán ampliarse de forma incremental.

## ADR-015: concurrencia optimista y escritura serializada

- **Estado:** aceptada.
- **Decisión:** usar `BEGIN IMMEDIATE`, comprobar `base_world_version`, actualizar con
  `WHERE state_version = expected_version` y exigir unicidad de decisión/ejecución por
  propuesta.
- **Motivo:** dos propuestas basadas en la misma versión no pueden ambas modificar el mundo;
  la primera confirma y la segunda se rechaza como obsoleta.
- **Consecuencias:** funciona entre conexiones a una misma base SQLite. No proporciona
  consenso distribuido ni escritura multi-nodo.

## ADR-016: borrado actual con evidencia histórica

- **Estado:** aceptada.
- **Decisión:** `entity.delete` elimina físicamente la entidad del estado actual, conservando
  sus datos en eventos y snapshots anteriores.
- **Motivo:** ofrecer una acción genérica pequeña sin inventar reglas de dependencias
  ecológicas o de dominio.
- **Consecuencias:** no existe restauración automática ni borrado en cascada de entidades
  relacionadas. Esas reglas deberán definirse antes de incorporar relaciones del dominio.

## ADR-017: solo ejecuciones exitosas y orden causal por versión

- **Estado:** aceptada.
- **Decisión:** revertir cualquier ejecución fallida sin persistir un `ExecutionRecord`.
  Ordenar las ejecuciones del historial por `resulting_state_version`, no solo por timestamp.
- **Motivo:** un registro de ejecución representa un cambio efectivo y las marcas temporales
  pueden empatar en plataformas con relojes de baja resolución.
- **Consecuencias:** los fallos de infraestructura no quedan aún en un registro de intentos;
  se considerará un registro separado cuando exista una necesidad operativa.

## ADR-018: inmutabilidad recursiva con serialización explícita

- **Estado:** aceptada; amplía ADR-011.
- **Decisión:** exponer colecciones como `Mapping`, congelar recursivamente diccionarios con
  `MappingProxyType` y arrays JSON con tuplas mediante `AfterValidator`. `BeforeValidator`
  normaliza estructuras ya congeladas cuando se reutilizan como entrada de otro modelo. Usar
  `PlainSerializer` para reconstruir diccionarios/listas solo al serializar. Las entidades y
  recursos de `WorldState` usan la misma estrategia.
- **Alternativas descartadas:** copias defensivas aisladas no proporcionan una garantía común;
  `MappingProxyType` sin serializador falla en `model_dump()` con Pydantic 2; una librería de
  estructuras persistentes añade una dependencia innecesaria.
- **Motivo:** impedir mutaciones directas y mediante referencias a los datos de entrada sin
  perder round-trips JSON ni cambiar el esquema de persistencia.
- **Consecuencias:** las operaciones internas que sustituyen colecciones deben construir o
  validar modelos con Pydantic. Los snapshots conservan los mismos datos y vuelven a quedar
  congelados al deserializar.

## ADR-019: snapshots de historial con lectura diferida en WAL

- **Estado:** aceptada.
- **Decisión:** añadir `read_transaction()` al puerto y ejecutar todas las consultas de
  `get_history()` dentro de un `BEGIN DEFERRED` SQLite. La primera lectura establece el
  snapshot; el éxito confirma y cualquier excepción revierte y libera la conexión.
- **Motivo:** evitar mezclar versiones entre consultas sin adquirir el bloqueo de escritor de
  `BEGIN IMMEDIATE`.
- **Consecuencias:** en WAL un escritor puede confirmar mientras el historial se lee, pero el
  lector conserva su fotografía anterior hasta salir. No se admiten transacciones anidadas en
  una misma conexión ni se ofrece aislamiento distribuido.

## ADR-020: motor puro y servicio transaccional

- **Estado:** aceptada.
- **Decisión:** separar `EcosystemEngine`, que transforma un `WorldState` en otro sin efectos
  externos, de `SimulationService`, que abre la transacción, comprueba versiones y persiste
  mediante `WorldRepository`. Cada ciclo genera un `CycleRecord` y eventos con `cycle_id`.
- **Motivo:** conservar el determinismo y la testabilidad del motor sin duplicar la lógica de
  persistencia, concurrencia y auditoría ya validada en la Fase 1.
- **Consecuencias:** el motor puede reutilizarse en pruebas, benchmarks o una futura extensión
  Rust. Toda escritura sigue pasando por el puerto del dominio.

## ADR-021: representación híbrida agregada e individual

- **Estado:** aceptada.
- **Decisión:** representar plantas y animales comunes como poblaciones agregadas por especie
  y región, y convertir poblaciones animales pequeñas en entidades `individual` cuando cruzan
  `individualize_below`. Los individuos conservan `population_id`, posición, energía y salud.
- **Motivo:** evitar simular miles de organismos irrelevantes y, a la vez, ofrecer detalle
  observable para animales destacados y para el visualizador.
- **Consecuencias:** la población total combina agregados e individuos. La individualización
  está limitada por `max_individuals`; no se simula comportamiento social ni pathfinding.

## ADR-022: puente JSON de corta duración y Godot sin autoridad

- **Estado:** aceptada.
- **Decisión:** comunicar Godot con Python mediante `OS.execute` sobre
  `python -m pantheon.simulation.cli`, con JSON en `stdout` y errores en `stderr`. El
  visualizador solo lee instantáneas y solicita `init`, `step`, `run` o `reset`.
- **Motivo:** evitar un servidor, WebSocket o API prematuros, y mantener una única autoridad
  sobre el estado y las reglas.
- **Consecuencias:** cada acción abre y cierra SQLite; es adecuado para este laboratorio y
  para pasos manuales o a velocidad limitada. Una comunicación de mayor frecuencia exigiría
  revisar el diseño.

## ADR-023: tiempo lógico y aleatoriedad derivada

- **Estado:** aceptada.
- **Decisión:** usar una época lógica fija (`2000-01-01T00:00:00Z`) más
  `cycle_duration_seconds * cycle`, identificadores `uuid5` y un RNG por especie, ciclo y
  etiqueta derivado de SHA-256. No usar el reloj de pared ni un RNG global compartido.
- **Motivo:** garantizar reproducibilidad entre ejecuciones, procesos y máquinas, y evitar que
  el orden de iteración altere los resultados.
- **Consecuencias:** `World.created_at` sigue siendo una marca de pared para auditoría, pero no
  participa en la simulación. Cambiar el orden de las reglas o las etiquetas del RNG cambia
  los resultados y requiere una nueva versión del motor.
