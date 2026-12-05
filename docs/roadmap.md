# Roadmap

El roadmap describe intención, no compromiso de fechas. Cada fase requiere objetivos,
criterios de aceptación y aprobación del propietario antes de avanzar.

## Fase 0 — Infraestructura de desarrollo

**Estado:** implementada y verificada.

Alcance de esta tarea:

- Estructura modular y paquete instalable con diseño `src`.
- uv, Python 3.11 de referencia y archivo de bloqueo.
- Configuración validada y `.env.example` sin secretos.
- Comprobación mínima de SQLite.
- Dockerfile, Compose y persistencia local.
- Ruff, mypy, pytest y workflow de CI.
- Documentación inicial y commit local si la identidad Git está disponible.

Quedan explícitamente fuera los agentes, la simulación y los proveedores de modelos.

## Fase 1 — Contratos del dominio y trazabilidad

**Estado:** implementada y verificada. La especificación y el ejemplo están en
`docs/domain.md`.

- Modelos Pydantic para mundo, estado, entidades, recursos, eventos, acciones y aprobaciones.
- Esquema SQLite versionado con `PRAGMA user_version` y puerto de persistencia sustituible.
- Identificadores UUID, fechas UTC y versiones optimistas; las semillas de simulación quedan
  para una fase de simulación.
- Auditoría de propuestas, evaluaciones, decisiones humanas, ejecuciones y eventos.
- Acciones genéricas de crear, actualizar atributos y eliminar entidades.
- Transacciones, prevención de duplicados, historial y pruebas de concurrencia y rollback.

### Fase 1.1 — Endurecimiento de contratos e integridad de lectura

**Estado:** implementada y verificada.

- Inmutabilidad recursiva de colecciones y datos JSON con round-trips Pydantic conservados.
- Snapshot WAL consistente para todas las consultas de `get_history()`.
- Pruebas de mutaciones anidadas, escritura concurrente durante lectura y liberación/rollback
  de conexiones.

## Fase 2 — Mundo persistente, simulación ecológica y visualizador

**Estado:** implementada y verificada. La documentación está en
[Simulación y visualizador](simulation.md).

- Motor ecológico puro y determinista con semilla, tiempo lógico y RNG derivado.
- Regiones, especies, asentamiento, recursos, alimentación, reproducción, mortalidad,
  capacidad de carga y extinción.
- Representación híbrida: poblaciones agregadas e individuos con individualización.
- Ciclos persistidos de forma atómica mediante `WorldRepository`, con historial y auditoría.
- Instantánea JSON y puente CLI para Godot; el visualizador no accede a SQLite ni decide
  ecología.
- Pruebas de determinismo, persistencia, rollback, concurrencia, instantánea y puente.
- Benchmarks reproducibles y documentados para escalas pequeña, media y grande.

## Fase 3 — Orquestación mínima y primeros Kamis

- Diseñar contratos de entrada/salida de Kami Sama, Naturaleza y Orden.
- Crear un grafo LangGraph pequeño con puntos explícitos de aprobación.
- Seleccionar un proveedor mediante una interfaz y mantener pruebas sin red.
- Implementar memoria mínima y políticas de manejo de errores.
- Evaluar coherencia, seguridad y coste antes de ampliar capacidades.

## Fase 4 — Evaluación del motor Rust

- Perfilar el motor Python para identificar cuellos de botella reales.
- Definir una FFI estable y criterios de equivalencia entre implementaciones.
- Evaluar PyO3/maturin y añadir un crate separado solo si se justifica.
- Automatizar builds para plataformas objetivo y pruebas de regresión diferencial.

## Fase 5 — Operación y expansión

- Añadir runtime persistente, healthchecks y observabilidad cuando sean necesarios.
- Definir respaldos, restauración, retención y migración de mundos.
- Revisar escalado y servicios externos únicamente a partir de necesidades medidas.
- Mantener revisión humana para decisiones irreversibles o de alto impacto.
