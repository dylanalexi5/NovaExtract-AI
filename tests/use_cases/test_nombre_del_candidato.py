"""
The candidate's name comes from what Presidio detects as PERSON in the
original text. The LLM still only sees '<PERSON>'.
"""

from unittest.mock import AsyncMock, Mock

import pytest
from presidio_analyzer import RecognizerResult
from presidio_anonymizer import AnonymizerEngine

from app.domain.interfaces import AnonymizedText, PIIAnonymizer
from app.domain.models import DocumentSource, RawDocument
from app.domain.schemas import CandidateProfile
from app.infrastructure.security.presidio_anonymizer import PresidioPIIAnonymizer
from app.use_cases.extract_information import ExtractInformationUseCase
from app.use_cases.ingest_document import IngestDocumentUseCase

TEXTO_ORIGINAL = "Ana Gómez\nana@correo.com\nTel 3001234567\n"
TEXTO_ANONIMIZADO = "<PERSON>\n<EMAIL_ADDRESS>\nTel <PHONE_NUMBER>\n"


def _documento(nombre: str | None) -> RawDocument:
    return RawDocument(
        filename="cv.pdf",
        source=DocumentSource.PDF,
        raw_text=TEXTO_ORIGINAL,
        sanitized_text=TEXTO_ANONIMIZADO,
        candidate_name=nombre,
    )


def _extractor() -> ExtractInformationUseCase:
    llm = AsyncMock()
    llm.extract.return_value = CandidateProfile(
        full_name="<PERSON>", email="<EMAIL_ADDRESS>", phone="<PHONE_NUMBER>"
    )
    return ExtractInformationUseCase(ai_extractor=llm)


async def test_el_nombre_detectado_reemplaza_al_marcador():
    resultado = await _extractor().execute(_documento("Ana Gómez"))

    assert resultado.profile.full_name == "Ana Gómez"
    # Nombre 0.15 + correo 0.10 + teléfono 0.05.
    assert resultado.confidence_score == 0.3


async def test_sin_nombre_detectado_el_campo_queda_vacio():
    resultado = await _extractor().execute(_documento(None))

    assert resultado.profile.full_name is None


class _AnonimizadorFalso(PIIAnonymizer):
    def __init__(self, nombres: tuple[str, ...]) -> None:
        self._nombres = nombres

    def anonymize(self, text: str) -> str:
        return TEXTO_ANONIMIZADO

    def anonymize_with_names(self, text: str) -> AnonymizedText:
        return AnonymizedText(text=TEXTO_ANONIMIZADO, person_names=self._nombres)


def _ingerir(nombres: tuple[str, ...]) -> RawDocument:
    parser = Mock()
    parser.extract_text.return_value = Mock(text=TEXTO_ORIGINAL, page_count=1)
    caso = IngestDocumentUseCase(parser=parser, anonymizer=_AnonimizadorFalso(nombres))
    return caso.execute(b"%PDF", "cv.pdf", "application/pdf")


@pytest.mark.parametrize(
    ("nombres", "esperado"),
    [
        (("Ana Gómez", "Carlos Ruiz"), "Ana Gómez"),
        (("Python", "Ana María Gómez-Ruiz"), "Ana María Gómez-Ruiz"),
        (("Ana 2", "R2D2"), None),
        ((), None),
    ],
)
def test_la_ingesta_guarda_el_primer_nombre_completo(nombres, esperado):
    assert _ingerir(nombres).candidate_name == esperado


def test_la_ingesta_sigue_entregando_el_texto_anonimizado():
    documento = _ingerir(("Ana Gómez",))

    assert documento.sanitized_text == TEXTO_ANONIMIZADO


class _AnalizadorFalso:
    """Devuelve resultados fijos, desordenados, como podría hacerlo Presidio."""

    def analyze(self, **_kwargs):
        return [
            RecognizerResult("EMAIL_ADDRESS", 10, 24, 1.0),
            RecognizerResult("PERSON", 0, 9, 0.85),
        ]


def _presidio_sin_modelo() -> PresidioPIIAnonymizer:
    anonimizador = object.__new__(PresidioPIIAnonymizer)
    anonimizador._entities = PresidioPIIAnonymizer.DEFAULT_ENTITIES
    anonimizador._score_threshold = 0.35
    anonimizador._analysis_language = "en"
    anonimizador._analyzer = _AnalizadorFalso()
    anonimizador._anonymizer = AnonymizerEngine()
    return anonimizador


def test_presidio_devuelve_los_nombres_en_orden_y_el_texto_anonimizado():
    resultado = _presidio_sin_modelo().anonymize_with_names(TEXTO_ORIGINAL)

    assert resultado.person_names == ("Ana Gómez",)
    assert resultado.text == "<PERSON>\n<EMAIL_ADDRESS>\nTel 3001234567\n"


def test_presidio_anonymize_sigue_devolviendo_solo_el_texto():
    assert _presidio_sin_modelo().anonymize(TEXTO_ORIGINAL) == (
        "<PERSON>\n<EMAIL_ADDRESS>\nTel 3001234567\n"
    )
