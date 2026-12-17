from __future__ import annotations

import io
import zipfile
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.backend import catalog, resume
from app.backend.config import Settings
from app.backend.errors import ApiError
from app.backend.server import create_app

PROFILE = "/api/v1/profile"
UPLOAD = f"{PROFILE}/resume"
TEST_TEXT = "Навыки: Python, SQL, InternalToolkit\nОпыт работы — 3 года 2 месяца\nРазрабатывал отчёты."


@pytest.fixture(autouse=True)
def clear_resume_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SALARYSENSE_RESUME_MODEL", raising=False)


def _docx(xml: str) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", xml)
    return output.getvalue()


def _pdf(text: str = "") -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(400, 400)
    if text:
        name = NameObject
        font = DictionaryObject({name("/Type"): name("/Font"), name("/Subtype"): name("/Type1"),
                                 name("/BaseFont"): name("/Helvetica")})
        page[name("/Resources")] = DictionaryObject({name("/Font"): DictionaryObject({name("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 14 Tf 50 350 Td ({text}) Tj ET".encode())
        page[name("/Contents")] = stream
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def test_text_and_office_extraction() -> None:
    xml = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>Навыки: Python, SQL</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>Опыт работы: 3 года 2 месяца</w:t><w:br/><w:t>Разрабатывал отчёты.</w:t></w:r></w:p>"
        "</w:body></w:document>"
    )
    extracted = resume.analyze("cv.DOCX", _docx(xml), catalog.SKILLS)
    assert extracted["skills"] == {"python": "Python", "sql": "SQL"}
    assert extracted["experienceMonths"] == 38
    assert extracted["experienceText"] == "3 года 2 месяца\nРазрабатывал отчёты."
    assert resume.decode("cv.txt", TEST_TEXT.encode("utf-16")) == ("cv.txt", TEST_TEXT)
    assert resume.analyze("cv.pdf", _pdf("Skills: Python, SQL"), catalog.SKILLS)["skills"] == extracted["skills"]


@pytest.mark.parametrize(("filename", "data", "status"), [
    ("cv.pdf", _pdf(), 422),
    ("cv.pdf", b"fake pdf", 422),
    ("cv.txt", b"\x00\x01binary", 422),
    ("cv.txt", b"x" * (resume.MAX_TEXT_CHARS + 1), 413),
    ("cv.exe", b"malformed", 415),
    ("cv.docx", _docx('<!DOCTYPE x [<!ENTITY x "x">]><x>&x;</x>'), 422),
])
def test_invalid_document(filename: str, data: bytes, status: int) -> None:
    with pytest.raises(ApiError) as error:
        resume.decode(filename, data)
    assert error.value.status == status


def test_model_output_requires_source_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(resume, "_local_completion", lambda _: {
        "skills": ["SQL", "Invented"],
        "experience": ["Разрабатывал отчёты.", "Руководил командой."],
    })
    result = resume.analyze("cv.txt", TEST_TEXT.encode(), catalog.SKILLS)
    assert result["analysisMode"] == "local-model"
    assert "Invented" not in result["skills"].values()
    assert "Руководил" not in result["experienceText"]


@pytest.mark.parametrize("endpoint", ["https://127.0.0.1:8082/v1", "http://localhost:8082/v1",
                                      "http://127.0.0.1:8082/v1?x=1", "http://192.0.2.1:8082/v1"])
def test_model_disallows_nonliteral_endpoint(monkeypatch: pytest.MonkeyPatch, endpoint: str) -> None:
    monkeypatch.setenv("SALARYSENSE_RESUME_MODEL", "test-alias")
    monkeypatch.setenv("SALARYSENSE_RESUME_BASE_URL", endpoint)

    def unexpected_connection(*args, **kwargs):
        pytest.fail("Invalid endpoint attempted a connection")

    monkeypatch.setattr(resume.http.client, "HTTPConnection", unexpected_connection)
    assert resume._local_completion("Synthetic text") == {}


def test_resume_profile_lifecycle(settings: Settings) -> None:
    app = create_app(replace(settings, demo_fixtures=False))
    with TestClient(app) as client, TestClient(app) as stranger:
        first = client.put(UPLOAD, params={"filename": "cv.txt"}, content=TEST_TEXT.encode())
        assert first.status_code == 200
        profile = first.json()
        assert profile["experienceMonths"] == 38
        assert profile["claims"]["python"] == 3
        assert profile["evidence"] == []
        assert "_resumeClaims" not in profile
        assert stranger.get(PROFILE).json()["resume"] is None

        assert client.patch(PROFILE, json={"addSkill": "InternalToolkit", "experienceText": "Мой опыт"}).is_success
        assert client.patch(PROFILE, json={"addSkill": "ManualTool", "experienceMonths": True}).status_code == 400
        assert client.put(UPLOAD, params={"filename": "cv.txt"}, content=b"").status_code == 422
        assert client.get(PROFILE).json()["resume"]["filename"] == "cv.txt"

        replaced = client.put(UPLOAD, params={"filename": "updated.txt"}, content=b"Skills: JavaScript").json()
        assert replaced["claims"] == {"javascript": 3, resume.skill_id("InternalToolkit"): 3}
        assert replaced["experienceMonths"] is None
        assert replaced["experienceText"] == "Мой опыт"
        assert list(replaced["customSkills"].values()) == ["InternalToolkit"]

        removed = client.delete(UPLOAD).json()
        assert removed["resume"] is None
        assert removed["claims"] == {resume.skill_id("InternalToolkit"): 3}
        assert removed["experienceText"] == "Мой опыт"
        assert client.delete(PROFILE).json()["customSkills"] == {}


def test_oversize_upload_does_not_change_profile(client: TestClient) -> None:
    original = client.get(PROFILE).json()
    response = client.put(UPLOAD, params={"filename": "cv.txt"}, content=b" " * (resume.MAX_UPLOAD_BYTES + 1))
    assert response.status_code == 413
    assert client.get(PROFILE).json() == original
