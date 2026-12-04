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
