"""Проверки RAG-конвейера и обработчика ``POST /ask``."""

from __future__ import annotations

import dataclasses
import io
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backend.config import Settings
from app.backend.rag import skill_reference
from app.backend.rag.answer import REFUSAL, RagService, cited_ids
from app.backend.rag.llm import LlmUnavailable
from app.backend.rag.quiz import QuizDraftError, validate_questions
from app.backend.server import create_app
from tests.support import CORPUS, FakeClient


def make_service(
    settings: Settings, corpus_path: Path, replies: list[str]
) -> tuple[RagService, FakeClient]:
    fake = FakeClient(replies)
    return RagService(settings, corpus_path=corpus_path, client=fake), fake


def test_grounded_answer_returns_cited_sources(
    settings: Settings, vector_corpus_path: Path
) -> None:
    service, fake = make_service(
        settings, vector_corpus_path, ["Короткая проверка подтверждает тему [D01]."]
    )
    result = service.answer("Что подтверждает короткая проверка?")
    assert result["answer"] == "Короткая проверка подтверждает тему [D01]."
    assert [source["id"] for source in result["sources"]] == ["D01"]
    assert result["sources"][0]["fragment"] == CORPUS["documents"][0]["text"]
    assert result["sources"][0]["title"] == CORPUS["documents"][0]["title"]
    assert result["sources"][0]["version"] == CORPUS["version"]
    assert "Фрагменты:" in fake.calls[0][1]["content"]
    assert len(fake.calls) == 1


def test_refusal_has_no_sources(settings: Settings, vector_corpus_path: Path) -> None:
    service, _ = make_service(settings, vector_corpus_path, [REFUSAL])
    trace = service.answer_with_trace("Что подтверждает короткая проверка?")
    assert trace.refused and trace.text == REFUSAL and not trace.sources


def test_missing_citation_is_retried_once(settings: Settings, vector_corpus_path: Path) -> None:
    service, fake = make_service(
        settings, vector_corpus_path, ["Ответ без ссылок.", "Короткая проверка [D01]."]
    )
    result = service.answer("Что подтверждает короткая проверка?")
    assert [source["id"] for source in result["sources"]] == ["D01"]
    assert len(fake.calls) == 2
    assert any("хотя бы одну ссылку" in message["content"] for message in fake.calls[1])


def test_ungrounded_answer_becomes_refusal(settings: Settings, vector_corpus_path: Path) -> None:
    service, fake = make_service(
        settings, vector_corpus_path, ["Просто ответ.", "И снова без ссылок."]
    )
    trace = service.answer_with_trace("Что подтверждает короткая проверка?")
    assert trace.refused and trace.text == REFUSAL and not trace.sources
    assert len(fake.calls) == 2


def test_unknown_citation_is_not_a_source(settings: Settings, vector_corpus_path: Path) -> None:
    service, _ = make_service(settings, vector_corpus_path, ["Факт [Z99].", "Факт [Z99][D01]."])
    result = service.answer("Что подтверждает короткая проверка?")
    assert [source["id"] for source in result["sources"]] == ["D01"]


def test_low_score_threshold_skips_model(settings: Settings, vector_corpus_path: Path) -> None:
    strict = dataclasses.replace(settings, rag_min_score=1000)
    service, fake = make_service(strict, vector_corpus_path, ["Не должен вызываться."])
    assert service.answer_with_trace("Что подтверждает короткая проверка?").sources == []
    assert fake.calls == []


def test_model_failure_is_reported(settings: Settings, vector_corpus_path: Path) -> None:
    service = RagService(
        settings,
        corpus_path=vector_corpus_path,
        client=FakeClient([], error=LlmUnavailable("модель упала")),
    )
    with pytest.raises(LlmUnavailable):
        service.answer("Что подтверждает короткая проверка?")


def test_citation_order_and_deduplication(settings: Settings, vector_corpus_path: Path) -> None:
    service, _ = make_service(
        settings, vector_corpus_path, ["Медиана [D03], совпадение [D02], снова [D03]."]
    )
    sources = service.answer("Как считается совпадение и медиана?")["sources"]
    assert [source["id"] for source in sources] == ["D03", "D02"]


def test_cited_ids_parsing() -> None:
    allowed = {"D01", "D02"}
    assert cited_ids("[D01, D02] и [D02]", allowed) == ["D01", "D02"]
    assert cited_ids("без ссылок", allowed) == []
    jobs = ["DV-trudvsem-492df440-ddba-11f1-8f75-1b460638d8af", "DV-trudvsem-42c8e390-d9d1-11f1-86de-0f73c66bc5cd"]
    assert cited_ids(f"[{jobs[0].lower()}, {jobs[1]}, DV-unknown]", set(jobs)) == jobs


def ask_app(settings: Settings, corpus_path: Path, replies: list[str]):
    fake = FakeClient(replies)
    rag = RagService(settings, corpus_path=corpus_path, client=fake)
    return create_app(settings, rag=rag), fake


def test_ask_endpoint_contract(settings: Settings, vector_corpus_path: Path) -> None:
    app, _ = ask_app(settings, vector_corpus_path, ["Короткая проверка подтверждает тему [D01]."])
    with TestClient(app) as client:
        response = client.post("/ask", json={"question": "Что подтверждает короткая проверка?"})
        assert response.status_code == 200
        assert "set-cookie" not in response.headers
        payload = response.json()
        assert payload["sources"][0]["id"] == "D01"
        assert set(payload) == {"answer", "sources", "answerMode"}
        assert payload["answerMode"] == "rag"
        assert client.post("/ask", json={"question": " "}).status_code == 400
        assert client.post("/ask", json={"question": "а" * 601}).status_code == 400
        assert client.get("/ask").status_code == 405
        fallback_app, fake = ask_app(settings, vector_corpus_path, [REFUSAL, "Общий ответ модели."])
    with TestClient(fallback_app) as client:
        question = "Что подтверждает короткая проверка на Марсе?"
        response = client.post("/ask", json={"question": question})
        assert response.status_code == 200
        assert response.json() == {"answer": "Общий ответ модели.", "sources": [], "answerMode": "model"}
        assert len(fake.calls) == 2
        assert fake.calls[-1][-1]["content"] == question

    no_hits_app, fake = ask_app(settings, vector_corpus_path, ["Общий ответ без поиска."])
    with TestClient(no_hits_app) as client:
        response = client.post("/ask", json={"question": "Сколько лун у Юпитера?"})
        assert response.json()["answerMode"] == "model"
        assert len(fake.calls) == 1


def test_ask_without_key_returns_503(settings: Settings, vector_corpus_path: Path) -> None:
    no_key = dataclasses.replace(settings, llm_api_key="")
    rag = RagService(no_key, corpus_path=vector_corpus_path)
    app = create_app(no_key, rag=rag)
    with TestClient(app) as client:
        response = client.post("/ask", json={"question": "Что подтверждает проверка?"})
        assert response.status_code == 503
        assert "ключ" not in response.json()["message"].lower()


def test_quiz_draft_requires_source_and_review_before_publication(settings: Settings) -> None:
    questions = [
        {
            "text": f"Вопрос {i + 1} про граничные значения?",
            "area": "Граничные значения",
            "options": ["один", "два", "три", "четыре"],
            "answer": i,
            "sourceId": "D32",
        }
        for i in range(3)
    ]
    with pytest.raises(QuizDraftError):
        validate_questions(json.dumps(questions), {"D34"})

    fake = FakeClient([json.dumps(questions)])
    rag = RagService(settings, client=fake)
    client = TestClient(create_app(settings, rag=rag))
    route = "/api/v1/editor/quiz-drafts"
    client.patch("/api/v1/profile", json={"roleId": "qa"})
    assert client.post(route, json={"roleId": "qa", "skillId": "docker"}).status_code == 400
    assert client.post(route, json={"roleId": "mobile", "skillId": "kotlin"}).status_code == 422
    response = client.post(route, json={"roleId": "qa", "skillId": "test-design"})
    assert response.status_code == 201
    draft = response.json()
    assert draft["status"] == "draft" and draft["answersReviewed"] is False
    assert [source["id"] for source in draft["sources"]] == ["D32"]
    assert all("answer" not in item for item in draft["questions"])
    material = f"/api/v1/editor/materials/{draft['id']}/1"
    attempt = f"/api/v1/checks/{draft['id']}/attempts"
    assert client.post(attempt, json={}).status_code == 404
    assert client.post(f"{material}/status", json={"status": "review"}).status_code == 409
    saved = client.patch(material, json={
        "questions": questions, "source": draft["source"], "rights": draft["rights"],
    })
    assert saved.status_code == 200 and saved.json()["answersReviewed"] is True
    assert client.post(f"{material}/status", json={"status": "review"}).status_code == 200
    assert client.post(f"{material}/status", json={"status": "published"}).status_code == 200
    opened = client.post(attempt, json={})
    assert opened.status_code == 200
    assert all("answer" not in item for item in opened.json()["questions"])


def test_middle_qa_question_retrieves_the_role_guide(settings: Settings) -> None:
    rag = RagService(settings)
    assert rag.retrieve("Какие навыки нужны на мидл QA?")[0].id == "D31"


def test_external_reference_keeps_revision_and_rejects_disambiguation(monkeypatch) -> None:
    pages = [{
        "ns": 0, "title": "Docker (software)", "revisions": [{"revid": 42}],
        "extract": "Docker runs applications in containers and uses images to package dependencies. " * 6,
    }]

    def reply(request, timeout):
        assert request.full_url.startswith("https://en.wikipedia.org/w/api.php?")
        return io.BytesIO(json.dumps({"query": {"pages": pages}}).encode())

    monkeypatch.setattr(skill_reference, "urlopen", reply)
    skill_reference._lookup.cache_clear()
    try:
        reference = skill_reference.find_skill_reference("Docker", "docker")
        assert reference.id == "W42"
        assert reference.document.source["url"] == "https://en.wikipedia.org/w/index.php?oldid=42"
        assert reference.document.source["licenseUrl"].endswith("/licenses/by-sa/4.0/")
        pages[0]["pageprops"] = {"disambiguation": ""}
        skill_reference._lookup.cache_clear()
        assert skill_reference.find_skill_reference("Docker", "docker") is None
    finally:
        skill_reference._lookup.cache_clear()


def test_vacancy_next_step_only_uses_matching_topic(settings: Settings) -> None:
    fake = FakeClient(["Сделай счётчик с функциональными обновлениями [D37]."])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    route = "/api/v1/vacancies/frontend-1/requirements"
    response = client.get(f"{route}/react/next-step").json()
    assert response["state"] == "ready"
    assert (response["roleId"], response["skillId"], response["topic"]) == ("frontend", "react", "state")
    assert response["vacancyVersion"] and response["profileRevision"] > 0
    assert [source["id"] for source in response["sources"]] == ["D37"]
    prompt = fake.calls[0][1]["content"]
    assert "[D37]" in prompt and "[D38]" not in prompt
    assert "frontend-1" not in prompt and "75%" not in prompt
    assert client.get(f"{route}/typescript/next-step").json() == {"state": "insufficient-context"}
    assert client.get(f"{route}/javascript/next-step").json() == {"state": "not-applicable"}
    assert client.get(f"{route}/nonexistent/next-step").status_code == 404
    assert len(fake.calls) == 1


def test_vacancy_unknown_skill_stays_separate_and_provider_error_is_local(settings: Settings) -> None:
    fake = FakeClient([], error=LlmUnavailable("offline"))
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    base = "/api/v1/vacancies"
    assert client.get(f"{base}/frontend-1/requirements/react/next-step").json() == {
        "state": "unavailable",
    }
    assert client.patch("/api/v1/profile", json={"roleId": "backend"}).status_code == 200
    assert client.get(f"{base}/frontend-1/requirements/react/next-step").json() == {
        "state": "not-applicable",
    }
    assert client.get(f"{base}/backend-1/requirements/sql/next-step").json() == {"state": "unknown"}
    match = client.get(f"{base}/backend-1").json()["match"]
    assert "SQL" in match["unknown"] and "SQL" not in match["gaps"]
    assert len(fake.calls) == 1


def test_ask_model_failure_returns_503(settings: Settings, vector_corpus_path: Path) -> None:
    rag = RagService(
        settings,
        corpus_path=vector_corpus_path,
        client=FakeClient([], error=LlmUnavailable("boom")),
    )
    app = create_app(settings, rag=rag)
    with TestClient(app) as client:
        response = client.post("/ask", json={"question": "Что подтверждает проверка?"})
        assert response.status_code == 503
        assert response.json()["message"] == "Модель временно недоступна. Попробуйте ещё раз."


def test_missing_corpus_allows_general_answer(settings: Settings, tmp_path: Path) -> None:
    rag = RagService(settings, corpus_path=tmp_path / "missing.json", client=FakeClient(["Общий ответ."]))
    app = create_app(settings, rag=rag)
    with TestClient(app) as client:
        response = client.post("/ask", json={"question": "Что подтверждает проверка?"})
        assert response.status_code == 200
        assert response.json() == {"answer": "Общий ответ.", "sources": [], "answerMode": "model"}


def test_grounded_answer_meta(settings: Settings, vector_corpus_path: Path) -> None:
    service, _ = make_service(settings, vector_corpus_path, ["Тема [D01]."])
    trace = service.answer_with_trace("Что подтверждает короткая проверка?")
    assert trace.model == "fake/model"
    assert trace.prompt_version
    assert trace.citations == ["D01"]
    assert json.dumps(trace.sources, ensure_ascii=False)
