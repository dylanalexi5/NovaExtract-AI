# Changelog

Formato basado en [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/).

## [Sin publicar]

### Agregado
- Licencia MIT.
- Migración inicial de Alembic que crea la tabla `documents` (#2).
- `docs/diseno.md` con el razonamiento de diseño de la prueba técnica.

### Cambiado
- README reescrito a partir del código: instalación, endpoints, flujo y anonimización (#4).
- `docker compose` deja `/docs` abierto por defecto y toma `ENVIRONMENT` de `.env` (#3).
