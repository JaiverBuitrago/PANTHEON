# Contratos del dominio y trazabilidad

## Alcance

El núcleo de `pantheon.world` es independiente del universo simulado, LangGraph, proveedores
LLM y SQLite. No contiene agentes ni reglas ecológicas. `pantheon.memory` proporciona el
adaptador SQLite intercambiable mediante el puerto `WorldRepository`.

## Contratos

| Modelo | Responsabilidad |
| --- | --- |
| `World` | Identidad, nombre, descripción, creación, configuración y versión actual |
| `WorldConfiguration` | Versión de configuración, unidad temporal y ajustes JSON estructurados |
| `WorldState` | Ciclo, versión, entidades y balances de recursos del estado actual |
| `Entity` | Identidad, mundo, categoría, tipo, nombre, atributos y fechas |
| `ResourceState` | Tipo de recurso, cantidad decimal, unidad y atributos |
| `WorldEvent` | Ocurrencia estructurada, entidades involucradas y correlación causal opcional |
| `ActionProposal` | Solicitud inmutable sobre una versión concreta; no tiene efectos laterales |
| `EvaluationRecord` | Resultado y justificación de un evaluador, con problemas estructurados |
| `DecisionRecord` | Aprobación o rechazo final, evaluaciones consideradas y enlace a ejecución |
| `ExecutionRecord` | Snapshots anterior/posterior, eventos y resultado de una ejecución exitosa |
| `WorldHistory` | Estado actual y evidencia completa de propuestas a ejecuciones |

Los modelos rechazan campos desconocidos y son inmutables por asignación y en su contenido
anidado. Las colecciones se exponen como `Mapping` o tuplas; los validadores congelan
recursivamente los datos y los serializadores reconstruyen diccionarios/listas solo durante
`model_dump()` o `model_dump_json()`. Esto también impide modificaciones mediante referencias
a los diccionarios de entrada.

Los campos `attributes`, `settings`, `data` y `details` son puntos de extensión JSON, no
sustitutos de los campos principales del dominio. Las fechas deben ser conscientes de zona
horaria y se normalizan a UTC. Los identificadores son UUID.

## Acciones genéricas

`ActionProposal.action` es una unión discriminada por `action_type`:

- `entity.create`: contiene un `EntityDraft` con identidad, categoría, tipo, nombre y atributos.
- `entity.update_attributes`: contiene `entity_id` y cambios no vacíos que se fusionan solo en
  `Entity.attributes`.
- `entity.delete`: contiene `entity_id` y elimina la entidad del estado actual si existe.

La unión valida los parámetros al construir la propuesta. El ejecutor vuelve a validar las
condiciones del estado: identificador único al crear y existencia al modificar o borrar. Las
acciones no alteran el ciclo y aumentan la versión exactamente en uno.

## Flujo y reglas

```text
                 crear ActionProposal
                          │
                          ▼
             ¿Mundo existe y versión actual?
                    │ sí          │ no
                    ▼             ▼
             guardar propuesta   rechazar
                    │
                    ▼
          registrar EvaluationRecord(s)
                    │
                    ▼
             registrar DecisionRecord
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
       rechazada            aprobada
          │                   │
          │                   ▼
          │         ¿Versión sigue vigente,
          │           aprobación válida y
          │           no existe ejecución?
          │                   │ sí
          │                   ▼
          │          BEGIN IMMEDIATE
          │                   │
          │                   ▼
          │        ejecutor puro de acción
          │                   │
          │                   ▼
          │     actualizar estado + eventos +
          │     ejecución + decisión + versión
          │                   │
          │                   ▼
          │              COMMIT
          │
          └──────► no se ejecuta
```

Una aprobación debe referenciar **todas** las evaluaciones registradas y todas deben tener
resultado `pass`. Solo existe una decisión final por propuesta. Una ejecución exige que la
versión base siga siendo actual. Los intentos que fallan revierten la transacción; en esta
iteración solo se guardan ejecuciones exitosas.

## Consulta y trazabilidad

Cada ejecución relaciona propuesta, decisión, estado anterior, estado posterior y eventos.
`WorldService.get_history(world_id)` devuelve también propuestas y evaluaciones. Todas sus
consultas comparten una transacción `BEGIN DEFERRED`: la primera lectura fija un snapshot WAL
y las siguientes permanecen en esa misma fotografía. Un escritor concurrente puede confirmar
sin alterar lo que ve el lector. Las ejecuciones se ordenan por versión resultante, lo que
evita ambigüedad cuando el reloj del sistema asigna la misma marca temporal a varias
operaciones.

## Ejemplo completo

Ejecutar el ejemplo aislado:

```console
uv run python scripts/domain_example.py
```

Uso con una base persistente:

```python
from pantheon.memory import SQLiteWorldRepository
from pantheon.world import (
    ActionProposal,
    CreateEntityAction,
    DecisionRecord,
    DecisionResult,
    EntityCategory,
    EntityDraft,
    EvaluationRecord,
    EvaluationResult,
    WorldService,
)

with SQLiteWorldRepository("data/pantheon.db") as repository:
    service = WorldService(repository)
    world = service.create_world(name="Example universe")

    draft = EntityDraft(
        category=EntityCategory.ENVIRONMENT,
        kind="region",
        name="Northern region",
        attributes={"coordinates": {"x": 10, "y": 20}},
    )
    proposal = ActionProposal(
        world_id=world.world_id,
        proposer="example-user",
        description="Register a region",
        action=CreateEntityAction(entity=draft),
        base_world_version=world.state_version,
    )
    service.submit_proposal(proposal)

    evaluation = EvaluationRecord(
        proposal_id=proposal.proposal_id,
        evaluator="example-reviewer",
        result=EvaluationResult.PASS,
        justification="The action is structurally valid",
    )
    service.record_evaluation(evaluation)

    decision = DecisionRecord(
        proposal_id=proposal.proposal_id,
        result=DecisionResult.APPROVED,
        decided_by="example-owner",
        evaluation_ids=(evaluation.evaluation_id,),
        reason="The change is approved",
    )
    service.record_decision(decision)

    execution = service.execute_proposal(world.world_id, proposal.proposal_id)
    history = service.get_history(world.world_id)

    assert history.world.state_version == 1
    assert history.state.entities[draft.entity_id].name == "Northern region"
    assert history.executions == (execution,)
    assert history.decisions[0].execution_id == execution.execution_id
```

No se utiliza ningún modelo de IA. Cerrar y volver a abrir `SQLiteWorldRepository` conserva
mundos, estado, historial y snapshots.

## Persistencia y concurrencia

- El esquema se migra al abrir el repositorio y usa `PRAGMA user_version`.
- El estado actual se normaliza en `worlds`, `world_states`, `entities` y `resources`.
- Las tablas `proposals`, `evaluations`, `decisions`, `executions` y `world_events` conservan
  la evidencia.
- Los snapshots JSON de ejecuciones son registros inmutables de auditoría, no el estado actual
  monolítico consultado por las acciones.
- `BEGIN IMMEDIATE` serializa escritores SQLite. La actualización condicional de versión evita
  confirmar un cambio basado en un estado obsoleto.
- `UNIQUE(proposal_id)` en decisiones y ejecuciones defiende la unicidad incluso ante errores
  de la capa de aplicación.

## Limitaciones actuales

- No hay acciones para recursos ni avance de ciclo.
- El borrado es físico en el estado actual; los snapshots y eventos conservan la entidad.
- No se almacenan intentos fallidos de ejecución ni evaluaciones de errores de infraestructura.
- Las transacciones de lectura y escritura no se anidan en una misma conexión.
- SQLite y el control de versión no proporcionan consenso distribuido ni escritura multi-nodo.
- Las consultas de ejecuciones cargan sus eventos individualmente; se optimizará si el volumen
  de historial lo justifica.
- No hay API externa, autenticación, autorización ni mecanismos de consenso entre evaluadores.
