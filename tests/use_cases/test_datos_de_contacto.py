"""
Contact data (email, phone) must come from the original text, which never
leaves the server, while the LLM keeps receiving only the anonymized text.

Before this fix the regex layer ran on the anonymized text, so it found
nothing and the profile came back with Presidio placeholders such as
'<EMAIL_ADDRESS>', which also counted towards the confidence score.
"""

from unittest.mock import AsyncMock

import pytest

from app.domain.models import DocumentSource, RawDocument
from app.domain.schemas import CandidateProfile
from app.infrastructure.extractors import extract_with_regex
from app.use_cases.extract_information import ExtractInformationUseCase

TEXTO_ORIGINAL = (
    "Ana Gómez\n"
    "Pasto, Colombia\n"
    "ana.gomez@correo.com | otra@correo.com\n"
    "Cel: +57 300 123 4567\n"
    "Desarrolladora en Acme 2019-2023\n"
)
TEXTO_ANONIMIZADO = (
    "<PERSON>\n"
    "<LOCATION>\n"
    "<EMAIL_ADDRESS> | <EMAIL_ADDRESS>\n"
    "Cel: <PHONE_NUMBER>\n"
    "Desarrolladora en Acme 2019-2023\n"
)


def _documento() -> RawDocument:
    return RawDocument(
        filename="cv.pdf",
        source=DocumentSource.PDF,
        content_type="application/pdf",
        raw_text=TEXTO_ORIGINAL,
        sanitized_text=TEXTO_ANONIMIZADO,
        page_count=1,
        char_count=len(TEXTO_ANONIMIZADO),
    )


def _llm_que_devuelve(perfil: CandidateProfile) -> AsyncMock:
    llm = AsyncMock()
    llm.extract.return_value = perfil
    return llm


PERFIL_CON_MARCADORES = CandidateProfile(
    full_name="<PERSON>",
    email="<EMAIL_ADDRESS>",
    phone="<PHONE_NUMBER>",
    location="<LOCATION>",
)


async def test_correo_y_telefono_salen_del_texto_original():
    caso = ExtractInformationUseCase(ai_extractor=_llm_que_devuelve(PERFIL_CON_MARCADORES))

    resultado = await caso.execute(_documento())

    assert resultado.profile.email == "ana.gomez@correo.com"
    assert resultado.profile.phone == "+57 300 123 4567"


async def test_el_llm_solo_recibe_el_texto_anonimizado():
    llm = _llm_que_devuelve(PERFIL_CON_MARCADORES)
    caso = ExtractInformationUseCase(ai_extractor=llm)

    await caso.execute(_documento())

    llm.extract.assert_called_once_with(text=TEXTO_ANONIMIZADO, response_model=CandidateProfile)


async def test_los_marcadores_quedan_vacios_y_no_suben_la_confianza():
    caso = ExtractInformationUseCase(ai_extractor=_llm_que_devuelve(PERFIL_CON_MARCADORES))

    resultado = await caso.execute(_documento())

    assert resultado.profile.full_name is None
    assert resultado.profile.location is None
    # Solo cuentan el correo (0.10) y el teléfono (0.05) reales.
    assert resultado.confidence_score == 0.15


def test_el_primer_correo_es_el_que_aparece_primero():
    resultado = extract_with_regex("x a@uno.com y luego b@dos.com y c@tres.com")

    assert resultado.emails == ["a@uno.com", "b@dos.com", "c@tres.com"]


def test_un_rango_de_anios_no_es_un_telefono():
    resultado = extract_with_regex("Acme 2019-2023\nTel 3001234567")

    assert resultado.phones == ["3001234567"]


@pytest.mark.parametrize(
    "texto",
    ["Ana <PERSON> trabajó", "<EMAIL_ADDRESS>", "Escribir a <EMAIL_ADDRESS>"],
)
def test_texto_con_marcadores_no_cuenta_como_dato(texto):
    perfil = ExtractInformationUseCase._sin_marcadores(CandidateProfile(full_name=texto))

    assert perfil.full_name is None
