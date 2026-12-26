"""
Shared Pytest Fixtures for NovaExtract AI.

This module provides mocks and dummy payloads to isolate tests from
external I/O (Database, Groq/OpenAI, and File System).
"""

import os

# Tests never reach a real database or LLM, but Settings validates these at
# import time. Placeholders let a fresh clone run `pytest` with no .env file.
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("OPENAI_API_KEY", "test-key-not-used")

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.infrastructure.database.models import Base


@pytest.fixture
async def test_db_engine():
    """
    In-memory SQLite engine shared across connections (StaticPool), used to
    exercise the real repository/commit code path without touching Postgres.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    await engine.dispose()


@pytest.fixture
def test_session_factory(test_db_engine):
    """Session factory bound to the in-memory test engine."""
    return async_sessionmaker(bind=test_db_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture
def mock_upload_file_content() -> bytes:
    """Simulates the binary bytes of an uploaded PDF."""
    return b"%PDF-1.4 mock content for unit tests"


@pytest.fixture
def mock_groq_llm_payload() -> dict:
    """
    Simulates the JSON dictionary that Groq/instructor returns
    when extracting a CandidateProfile successfully.
    """
    return {
        "full_name": "Dylan M",
        "email": "dylan@example.com",
        "phone": "+1234567890",
        "location": "Remote",
        "professional_summary": "Senior QA Engineer",
        "skills": ["Python", "Pytest", "FastAPI"],
        "years_of_experience": 5,
        "work_experience": [
            {
                "job_title": "QA Engineer",
                "company": "Tech Corp",
                "duration": "2020-2023",
                "description": "Automated testing.",
            }
        ],
        "education": [
            {
                "degree": "B.S. Computer Science",
                "institution": "University of Tech",
                "year": "2020",
            }
        ],
        "languages": ["English", "Spanish"],
    }
