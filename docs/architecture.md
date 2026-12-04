# Arquitectura prevista

## Objetivo y límites actuales

PANTHEON se diseñará como un sistema multiagente para mundos virtuales persistentes. Esta
fase establece fronteras de módulos, gestión reproducible de dependencias, validación de
configuración, persistencia SQLite mínima y una ruta de ejecución local y en contenedor.

No existe todavía lógica de negocio, comportamiento de agentes, grafos LangGraph, modelos del
mundo, memoria, integración con proveedores ni motor de simulación.

## Estado de los componentes

| Componente | Responsabilidad prevista | Estado |
| --- | --- | --- |
| `common` | Configuración validada y diagnóstico del entorno | Implementación mínima verificable |
| `agents` | Kami Sama, Naturaleza y Orden | Solo namespace; no implementado |
| `orchestration` | Grafos, transiciones y políticas de coordinación | Reservado para LangGraph |
| `world` | Contratos y operaciones del mundo persistente | No implementado |
| `memory` | Memoria de agentes y del mundo | No implementado |
| `providers` | Adaptadores intercambiables de modelos | Sin proveedor seleccionado |
| `simulation` | Fachada estable para el motor de simulación | No implementado |
| SQLite | Persistencia inicial | Solo comprobación de conexión y consulta |
| Docker | Entorno reproducible de ejecución | Servicio CLI de corta duración |
| CI | Calidad, pruebas y ejecución del contenedor | Workflow preparado |

## Vista lógica futura

```text
Objetivos y aprobaciones del propietario
                    │
                    ▼
        Orquestación con LangGraph
          ┌─────────┼─────────┐
          ▼         ▼         ▼
      Kami Sama   Naturaleza   Orden
          └─────────┼─────────┘
                    ▼
        Contratos Pydantic del mundo
                    │
          ┌─────────┴─────────┐
          ▼                   ▼
   Fachada de simulación     Memoria
          │                   │
          ▼                   ▼
   Motor Python/Rust       SQLite inicial
```

Los proveedores de modelos quedarán detrás de adaptadores en `providers`; los agentes no
deberán depender directamente del SDK de un proveedor. Las decisiones importantes deberán
representarse como acciones explícitas y auditables sujetas a aprobación, no como efectos
ocultos en prompts.

## Fronteras y dependencias

- `world` definirá contratos independientes de frameworks de agentes.
- `simulation` consumirá esos contratos y expondrá operaciones deterministas cuando sea
  posible.
- `agents` propondrá acciones usando interfaces, sin acceder directamente a infraestructura.
- `orchestration` coordinará el flujo y las aprobaciones mediante LangGraph.
- `memory` y los adaptadores de persistencia implementarán puertos definidos por el dominio.
- `common` solo contendrá capacidades compartidas; no debe convertirse en un contenedor de
  lógica del dominio.

Estas reglas son intenciones arquitectónicas para fases posteriores, no módulos ya
implementados.

## Persistencia

SQLite se selecciona para la primera iteración por su bajo coste operativo. Actualmente solo
se valida que el archivo pueda abrirse y responder a `SELECT 1`. Antes de almacenar mundos se
deberán decidir migraciones, esquema, transacciones, concurrencia, respaldos y políticas de
retención. No se añade PostgreSQL, Redis ni un broker sin una necesidad demostrada.

## Preparación para Rust

El código Python futuro accederá al motor mediante una fachada estable en
`pantheon.simulation`. Una fase posterior podrá añadir un crate independiente, por ejemplo
`crates/pantheon_engine/`, y compilar una extensión con PyO3/maturin tras evaluar esas
herramientas. La fachada mantendrá aislados los agentes y la orquestación frente al lenguaje
de implementación, evitando una reconstrucción del repositorio.

No se han añadido Rust, PyO3 ni maturin a las dependencias actuales.

## Despliegue y ejecución

La misma configuración basada en variables funciona dentro y fuera de Docker. La imagen usa
Python 3.11, dependencias bloqueadas, usuario no root, raíz de solo lectura y un volumen
específico para datos. El proceso actual es un diagnóstico que termina; cuando exista un
servicio persistente se definirán healthcheck, ciclo de vida y observabilidad apropiados.
