# NovaExtract AI

[![ci](https://github.com/dylanalexi5/NovaExtract-AI/actions/workflows/ci.yml/badge.svg)](https://github.com/dylanalexi5/NovaExtract-AI/actions/workflows/ci.yml)

API en **FastAPI** que recibe un CV en PDF y devuelve un perfil estructurado (experiencia, educación, habilidades, idiomas). Saca el texto con **PyMuPDF**, anonimiza los datos personales en local con **Microsoft Presidio**, pide los campos a un LLM compatible con la API de OpenAI (por defecto **Llama 3.3 70B en Groq**) a través de **instructor**, y guarda el resultado en **PostgreSQL** con una cola de revisión humana.

Es un MVP que nació como prueba técnica. El razonamiento de negocio y las propuestas que no están construidas viven en [docs/diseno.md](docs/diseno.md).

---

## Instalación

### Requisitos
- Docker y Docker Compose (recomendado), o Python 3.11 con Poetry y un PostgreSQL propio.
- Una API key de Groq ([console.groq.com](https://console.groq.com/keys)) u otro proveedor compatible con OpenAI.

### Opción 1: Docker Compose
```bash
cp .env.example .env
# En .env, pon tu API key en OPENAI_API_KEY (la app usa el cliente de OpenAI apuntando a Groq)

docker compose up --build -d
```
Levanta la API y PostgreSQL 15. Al arrancar, el contenedor corre `alembic upgrade head` y crea la tabla `documents`. La documentación interactiva queda en `http://localhost:8000/docs` (se apaga si pones `ENVIRONMENT=production`).

### Opción 2: Local con Poetry
```bash
cp .env.example .env        # ajusta DATABASE_URL a tu PostgreSQL y pon OPENAI_API_KEY
poetry install
poetry run python -m spacy download en_core_web_lg
poetry run alembic upgrade head
poetry run uvicorn app.main:app --reload
```

### Pruebas y calidad
```bash
poetry install --with dev
poetry run pytest -v          # 27 pruebas
poetry run ruff check .       # lint
poetry run mypy app           # tipos en modo estricto
```
Los tests no necesitan red, PostgreSQL, API key ni `.env`: usan SQLite en memoria, simulan el parser y el LLM, y ponen valores de prueba en la configuración. GitHub Actions corre lint, tipos, pruebas y la construcción de la imagen Docker en cada push y pull request.

### Ejemplo
```bash
curl -F "file=@mi_cv.pdf" http://localhost:8000/api/v1/extract/pdf
```
```json
{
  "document_id": "6f1c2a4e-…",
  "status": "PENDING",
  "confidence_score": 0.8,
  "extracted_data": {
    "full_name": "Ana Gómez",
    "email": "ana@example.com",
    "skills": ["Python", "SQL", "FastAPI"],
    "work_experience": [{"job_title": "Analista de datos", "company": "…"}]
  }
}
```

---

## Endpoints

| Método | Ruta | Qué hace |
| :--- | :--- | :--- |
| `GET` | `/health` | Estado de la API. |
| `POST` | `/api/v1/extract/pdf` | Recibe un PDF (`multipart/form-data`, campo `file`), lo procesa y guarda el resultado. Responde `document_id`, `status`, `confidence_score` y `extracted_data`. |
| `GET` | `/api/v1/documents/pending` | Lista los documentos en estado `PENDING`. |
| `PATCH` | `/api/v1/documents/{document_id}/status` | Cambia el estado a `APPROVED` o `REJECTED` tras la revisión humana. |

Errores de `POST /extract/pdf`: 415 si el archivo no es `.pdf`; 400 si el PDF está vacío, cifrado, sin texto o falla la anonimización; 429 si el proveedor limita las peticiones; 504 si el LLM no responde a tiempo (30 s por intento); 502 si el LLM falla de otra forma.

---

## Cómo funciona

```mermaid
flowchart TD
    A[PDF subido a POST /api/v1/extract/pdf] --> B[PyMuPDFParser<br/>texto por bloques, en orden de lectura]
    B --> C[PresidioPIIAnonymizer<br/>reemplaza datos personales por marcadores]
    B --> D[Capa regex sobre el texto original<br/>correo y teléfono]
    C --> N[Nombres detectados como PERSON<br/>se quedan en el servidor]
    N --> F
    C --> E[AIExtractor<br/>LLM + instructor → CandidateProfile]
    D --> F[Fusión<br/>nombre, correo y teléfono reales reemplazan los marcadores]
    E --> M[Se vacían los campos<br/>que solo traen un marcador]
    M --> F
    F --> G[Puntaje de confianza<br/>suma de pesos por campo lleno]
    G -->|0.85 o más| H[APPROVED]
    G -->|menos de 0.85| I[PENDING → revisión humana]
    H --> J[(PostgreSQL: tabla documents)]
    I --> J
```

1. **Lectura del PDF** (`app/infrastructure/parsers/pdf_parser.py`). PyMuPDF abre el archivo en memoria y junta los bloques de texto ordenados de arriba abajo y de izquierda a derecha. Rechaza un archivo vacío, uno que no puede abrir, uno cifrado y uno sin texto (por ejemplo, un escaneo sin OCR).
2. **Anonimización** (`app/infrastructure/security/presidio_anonymizer.py`). Detalle en la sección siguiente.
3. **Extracción híbrida** (`app/use_cases/extract_information.py`).
   - Las expresiones regulares (`app/infrastructure/extractors/__init__.py`) buscan correos, teléfonos, URLs, LinkedIn y rangos de fechas en el **texto original**, que no sale del servidor. En la fusión solo se usan el primer correo y el primer teléfono que aparecen.
   - El LLM recibe solo el texto anonimizado y debe responder con el esquema Pydantic `CandidateProfile` (`app/domain/schemas.py`). Como ahí el nombre, el correo, el teléfono y la ubicación son marcadores, esos campos se vacían antes de la fusión.
   - El nombre sale de lo que Presidio detectó como `PERSON` en el texto original: se toma el primero que parece un nombre completo (2 a 5 palabras, sin dígitos). Si la respuesta no cumple el esquema, instructor vuelve a preguntar (`max_retries=2`); si hay límite de peticiones o timeout, tenacity hace hasta 3 intentos con espera creciente. La temperatura es 0.
4. **Confianza.** No la calcula el LLM. Es una suma de pesos según qué campos quedaron llenos: nombre 0.15, correo 0.10, teléfono 0.05, ubicación 0.05, resumen 0.10, habilidades 0.20 (completo desde 5), años de experiencia 0.05, experiencia laboral 0.20 (completo desde 2 cargos), educación 0.05 e idiomas 0.05.
5. **Revisión humana.** Con 0.85 o más el documento queda `APPROVED`; con menos queda `PENDING` y aparece en `/documents/pending`.
6. **Persistencia** (`app/infrastructure/database/`). SQLAlchemy 2.0 asíncrono con asyncpg. Se guarda el resultado completo en `extracted_data` (JSONB), con el nombre, el correo y el teléfono reales; el texto original no se guarda (`raw_text` queda como `"REDACTED"`).

La IA solo está en el paso del LLM. Leer el PDF, anonimizar, validar y guardar son pasos deterministas.

---

## Anonimización

- **Qué se detecta:** `PERSON`, `EMAIL_ADDRESS`, `PHONE_NUMBER`, `CREDIT_CARD`, `IBAN_CODE`, `IP_ADDRESS`, `LOCATION` y `URL`, con un umbral de confianza de 0.35.
- **Cómo se reemplaza:** cada hallazgo cambia por su tipo entre signos, por ejemplo `<PERSON>` o `<EMAIL_ADDRESS>`.
- **Con qué:** Presidio corre en local con el modelo de spaCy `en_core_web_lg` y análisis en inglés. Correos, teléfonos, tarjetas e IP se detectan por patrones; nombres y lugares, por el modelo de lenguaje.
- **Qué sale de la máquina:** al proveedor del LLM solo llega el texto anonimizado. El nombre, el correo y el teléfono se sacan del texto original en el servidor.

### Limitaciones conocidas
- La **ubicación** queda vacía: el LLM solo ve `<LOCATION>`.
- El **nombre** depende de que Presidio lo detecte. Si el CV abre con otro nombre (por ejemplo, una referencia), se toma ese.
- El modelo de spaCy es de inglés. En CVs en español detecta peor nombres y lugares. `scripts/setup_nlp_models.py` descarga también `es_core_news_md`, pero el anonimizador no lo usa.

---

## Estructura

```text
app/
├── api/              # Routers de FastAPI e inyección de dependencias
├── core/config.py    # Configuración con pydantic-settings (lee .env)
├── domain/           # Esquemas, modelos, interfaces y excepciones
├── infrastructure/   # PyMuPDF, Presidio, regex, cliente LLM y base de datos
└── use_cases/        # Ingesta y extracción
migrations/           # Alembic
tests/
```

---

## Licencia

MIT. Ver [LICENSE](LICENSE).

---

## Autor

**Dylan Alexis Rivera Ordoñez**  
*Licenciado en Informática | Desarrollador de Software | IA Aplicada & Backend*  
📍 Pasto, Colombia  
📧 **Email:** [Dylanpasto@hotmail.com](mailto:Dylanpasto@hotmail.com)  
🐙 **GitHub:** [github.com/dylanalexi5](https://github.com/dylanalexi5)  
💼 **LinkedIn:** [linkedin.com/in/dylan-rivera-915ba220b](https://www.linkedin.com/in/dylan-rivera-915ba220b)

