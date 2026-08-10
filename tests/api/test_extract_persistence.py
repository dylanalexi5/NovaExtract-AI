"""
Integration tests for the /extract/pdf persistence path.

These tests exercise the full HTTP endpoint -> use case -> repository -> DB
chain and then query the test database directly, so they catch the class of
bug where the endpoint returns 200/201 but the row was never actually
committed (previously: PostgresDocumentRepository.save() only called
flush(), never commit()).

The PDF parsing / LLM extraction dependencies are stubbed (they are external
I/O, already covered by tests/use_cases/test_extraction.py); the database
dependency is wired to a real in-memory SQLite engine so the repository's
commit/rollback logic runs for real.
"""

import uuid
from unittest.mock import AsyncMock, Mock

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.api.dependencies import (
    get_document_repository,
    get_extract_use_case,
    get_ingest_use_case,
)
from app.domain.models import DocumentSource, RawDocument
from app.domain.schemas import CandidateProfile, ExtractionResult
from app.infrastructure.database.models import DocumentModel, DocumentStatus
from app.infrastructure.database.repository import PostgresDocumentRepository
from app.main import app


@pytest.fixture
def mock_raw_document() -> RawDocument:
    return RawDocument(
        filename="candidate.pdf",
        source=DocumentSource.PDF,
        content_type="application/pdf",
        raw_text="Dylan M raw text",
        sanitized_text="Dylan M sanitized text",
        page_count=1,
        char_count=25,
    )


@pytest.fixture
def mock_extraction_result(mock_groq_llm_payload: dict) -> ExtractionResult:
    return ExtractionResult(
        profile=CandidateProfile(**mock_groq_llm_payload),
        confidence_score=0.95,  # >= 0.85 -> APPROVED, no human review needed
        source_filename="candidate.pdf",
        extraction_method="hybrid",
    )


@pytest.fixture(autouse=True)
def _stub_pipeline(mock_raw_document, mock_extraction_result):
    """Stubs ingestion/extraction so only the persistence path is under test."""
    ingest_use_case = Mock()
    ingest_use_case.execute.return_value = mock_raw_document

    extract_use_case = AsyncMock()
    extract_use_case.execute.return_value = mock_extraction_result

    app.dependency_overrides[get_ingest_use_case] = lambda: ingest_use_case
    app.dependency_overrides[get_extract_use_case] = lambda: extract_use_case

    yield

    app.dependency_overrides.pop(get_ingest_use_case, None)
    app.dependency_overrides.pop(get_extract_use_case, None)


@pytest.fixture
def use_real_test_db(test_session_factory):
    """Wires the repository dependency to the real in-memory SQLite session."""

    async def _get_repository():
        async with test_session_factory() as session:
            yield PostgresDocumentRepository(session=session)

    app.dependency_overrides[get_document_repository] = _get_repository
    yield
    app.dependency_overrides.pop(get_document_repository, None)


@pytest.mark.asyncio
async def test_extract_pdf_actually_persists_document_to_database(
    use_real_test_db, test_session_factory, mock_upload_file_content
):
    """
    Calls the full /extract/pdf endpoint over HTTP, then queries the database
    directly (a second, independent session) to confirm the row was really
    committed -- not just that the endpoint answered 201.
    """
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/api/v1/extract/pdf",
            files={"file": ("candidate.pdf", mock_upload_file_content, "application/pdf")},
        )

    assert response.status_code == 201
    document_id = uuid.UUID(response.json()["document_id"])

    async with test_session_factory() as verification_session:
        result = await verification_session.execute(
            select(DocumentModel).where(DocumentModel.id == document_id)
        )
        saved_document = result.scalar_one_or_none()

    assert saved_document is not None, "Document was not committed to the database"
    assert saved_document.filename == "candidate.pdf"
    assert saved_document.status == DocumentStatus.APPROVED
    assert saved_document.extracted_data["profile"]["full_name"] == "Dylan M"


@pytest.mark.asyncio
async def test_extract_pdf_returns_500_when_commit_fails(mock_upload_file_content):
    """
    If persistence fails (e.g. the commit raises), the endpoint must return a
    real error instead of silently faking a 201 with a throwaway UUID.
    """
    failing_session = AsyncMock()
    failing_session.add = Mock()
    failing_session.commit.side_effect = RuntimeError("simulated database failure")

    async def _get_failing_repository():
        yield PostgresDocumentRepository(session=failing_session)

    app.dependency_overrides[get_document_repository] = _get_failing_repository
    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/extract/pdf",
                files={"file": ("candidate.pdf", mock_upload_file_content, "application/pdf")},
            )
    finally:
        app.dependency_overrides.pop(get_document_repository, None)

    assert response.status_code == 500
    failing_session.rollback.assert_awaited_once()
