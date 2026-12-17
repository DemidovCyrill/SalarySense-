"""Production knowledge answers, evidence gating and versioned rubrics."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.backend import catalog, market_skills
from app.backend import vacancy_feed as feed
from app.backend.rag.answer import REFUSAL, RagService
from app.backend.server import create_app
from tests.support import FakeClient


def test_live_chat_retrieves_public_vacancies_skill_facts_esco_and_practice(settings, monkeypatch):
    settings = replace(settings, demo_fixtures=False)
    source = feed._snapshot_source(feed.HABR_SOURCE, feed.HABR_URL, "habr")
    vacancy = {
        "id": "habr-test-qa", "roleId": "qa", "title": "Инженер QA в Сигнале", "company": "Сигнал",
        "region": "Москва", "format": "Удалённо", "level": "Middle", "mode": "live", "source": source["source"],
        "snapshotVersion": source["version"], "published": source["date"], "fetched": source["date"],
        "status": "active", "salary": None, "requirements": [], "listedSkills": ["REST API"],
        "descriptionSkills": ["Postman"], "description": "Внутренние контакты: qa@example.invalid",
        "url": "https://career.habr.com/vacancies/1000",
    }
    old = (datetime.now(UTC).date() - timedelta(days=20)).isoformat()
    jobs = [
        vacancy,
        {**vacancy, "id": "habr-test-demo", "company": "Демонстрационная компания", "mode": "demo"},
        {**vacancy, "id": "habr-test-old", "company": "Устаревшая компания", "fetched": old},
    ]
    feed._save_snapshot(settings.vacancy_snapshot_path, source, {job["id"]: job for job in jobs})
    generated = [{
        "text": f"Новая задача по исключениям Python {i}", "area": "Исключения",
        "options": ["Один", "Два", "Три", "Четыре"], "answer": 0, "sourceId": "D40",
    } for i in range(3)]
    skill_source = f"DS-{market_skills.skill_id('Postman')}"
    fake = FakeClient([
        "У Сигнала нужна проверка REST API и работа с Postman. [DV-habr-test-qa]",
        f"Postman встречается у тестировщиков. [{skill_source}]",
        "[DS-market-placeholder]",
        "[DS-market-placeholder]",
        "Вопрос вне базы.",
        "ESCO перечисляет навыки специалиста по интерфейсам. [DE-frontend-1]",
        "Открытые задачи посвящены обработке исключений. [DQ-d40]",
        json.dumps(generated),
        "Docker запускает приложения из образов. [d53]",
        "Python — интерпретируемый язык программирования. [D52]",
    ])
    monkeypatch.setattr(RagService, "client", lambda _: fake)
    client = TestClient(create_app(settings))

    def ask(question):
        response = client.post("/ask", json={"question": question})
        assert response.is_success
        return response.json()

    found = ask("Найди мне вакансии QA с Postman в компании Сигнал по Москве")
    assert found["answerMode"] == "rag"
    assert found["sources"][0]["url"] == vacancy["url"]
    assert found["sources"][0]["version"] == vacancy["snapshotVersion"]
    assert "Postman" in found["sources"][0]["fragment"]
    market_skill = ask("Где встречается Postman?")
    assert market_skill["answerMode"] == "rag" and market_skill["sources"][0]["id"] == skill_source
    fallback = ask("Как часто встречается Postman?")
    assert fallback["answerMode"] == "model" and not fallback["sources"]
    assert "1 из 1" in fake.calls[1][1]["content"] and "Навык Postman" in fake.calls[1][1]["content"]
    esco = ask("Какие навыки ESCO есть у Frontend-разработчика?")
    assert esco["sources"][0]["version"] == catalog.ESCO["version"]
    assert esco["sources"][0]["url"] == catalog.ESCO["occupations"]["frontend"]["uri"]
    assert "DE-designer" not in fake.calls[-1][1]["content"]
    practice = ask("Покажи примеры вопросов по Python")
    assert practice["sources"][0]["id"] == "DQ-d40"
    assert "блоке else" in practice["sources"][0]["fragment"]
    assert "DQ-d41" not in fake.calls[-1][1]["content"]
    assert ask("Составь вопросы для проверки навыка Python")["sources"][0]["id"] == "D40"
    assert "Открытые примеры по теме" in fake.calls[-1][1]["content"]
    for question, source_id in (("Что такое Docker?", "D53"), ("Объясни, что такое Python?", "D52")):
        definition = ask(question)
        assert definition["answerMode"] == "rag" and definition["sources"][0]["id"] == source_id
        prompt = fake.calls[-1][1]["content"]
        assert f"[{source_id}]" in prompt and "[DQ-" not in prompt and "[DV-" not in prompt

    sent = "\n".join(messages[1]["content"] for messages in fake.calls)
    assert all(text not in sent for text in ("qa@example.invalid", "habr-test-demo", "habr-test-old"))
    assert all(question["text"] not in sent for item in catalog.LEARNING_CHECKS for question in item["questions"])
    reference_hits = client.app.state.rag.retrieve("REST API")
    assert reference_hits and all(hit.id[1:].isdigit() for hit in reference_hits)


def test_live_skills_and_vacancies_use_session_evidence(settings):
    settings = replace(settings, demo_fixtures=False)
    source = feed._snapshot_source(feed.HABR_SOURCE, feed.HABR_URL, "habr")
    template = {
        "roleId": "backend",
        "company": "Работодатель",
        "region": "Москва",
        "format": "Удалённо",
        "mode": "live",
        "source": feed.HABR_SOURCE,
        "snapshotVersion": source["version"],
        "published": source["date"],
        "fetched": source["date"],
        "status": "active",
        "salary": None,
        "requirements": [],
        "level": "Middle",
    }
    jobs = {}
    for number, labels in enumerate((["SQL", "PostgreSQL"], ["SQL", "Python", "Git"], ["Python"]), 1):
        identifier = f"habr-{number}"
        jobs[identifier] = {
            **template,
            "id": identifier,
            "title": f"Middle Backend {number}",
            "listedSkills": labels,
            "url": f"https://career.habr.com/vacancies/{number}",
        }
    jobs["habr-4"] = {
        **template,
        "id": "habr-4",
        "roleId": "qa",
        "title": "Middle QA",
        "listedSkills": ["Тест-дизайн"],
        "url": "https://career.habr.com/vacancies/4",
    }
    feed._save_snapshot(settings.vacancy_snapshot_path, source, jobs)
    fake = FakeClient([
        "Начни с наиболее частых навыков.",
        "Начни с наиболее частых навыков. [D51]",
        "Сначала пройди проверку навыка. [D50]",
        "Выбери знакомый навык для проверки. [D50]",
        "Сравни вакансии по подтверждённым навыкам. [D50]",
        "Подходит на 999%. [D50]",
        "Пожалуйста, выбери свою роль, чтобы я мог подобрать вакансии под тебя. [D50]",
        "Начни с навыков, которые чаще всего встречаются. [D51]",
        "Начни с тест-дизайна. [D51]",
        "Сначала выбери роль. [D51]",
    ])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    init = client.get("/api/v1/bootstrap").json()
    assert init["claimScale"] == "binary"
    for role in init["roles"]:
        rubric = client.get(f"/api/v1/criteria/{role['id']}").json()
        assert {item["level"] for item in rubric} == set(catalog.LEVELS)
        assert all(
            [row["dimension"] for row in item["content"]] == catalog.DIMENSIONS for item in rubric
        )
    client.patch("/api/v1/profile", json={"roleId": "backend"})
    client.patch("/api/v1/profile", json={"claim": {"id": "git", "known": True}})

    demand = client.post("/ask", json={"question": "Какие навыки нужны на мидл backend?"}).json()
    assert "Middle" in demand["answer"] and "SQL — 2 из 3" in demand["answer"]
    assert demand["answerMode"] == "rag" and "Начни с" in demand["answer"]
    assert "[D51]" in demand["answer"] and "[M01]" in demand["answer"]
    assert demand["sources"][1]["version"] == "levels-v1"
    assert "SQL — 2 из 3" in fake.calls[0][1]["content"]
    assert "пропущена ссылка" in fake.calls[1][-1]["content"]
    query = {"question": "Подбери вакансии под меня"}
    assert "хотя бы одну проверку" in client.post("/ask", json=query).json()["answer"]

    check_id = "backend-sql-integrity"
    material = next(item for item in catalog.LEARNING_CHECKS if item["id"] == check_id)
    start = f"/api/v1/checks/{check_id}/attempts"
    assert client.post(start, json={}).status_code == 409
    claim = {"id": material["skillId"], "known": True}
    profile = client.patch("/api/v1/profile", json={"claim": claim}).json()
    assert material["skillId"] in profile["claims"]
    assert "хотя бы одну проверку" in client.post("/ask", json=query).json()["answer"]
    attempt = client.post(start, json={}).json()
    path = f"/api/v1/attempts/{attempt['id']}"
    for index, question in enumerate(material["questions"]):
        assert client.put(f"{path}/answers/{index}", json={"option": question["answer"]}).is_success
    done = client.post(f"{path}/finish").json()
    assert done["result"]["correct"] == done["result"]["total"]
    assert done["profile"]["attempts"][0]["skillId"] == material["skillId"]
    assert client.post(start, json={}).json()["id"] != attempt["id"]
    result = client.post("/ask", json=query).json()
    assert [item["percent"] for item in result["vacancies"]] == [100, 33]
    assert result["answerMode"] == "rag"
    assert "[D50]" in result["answer"] and "[M01]" in result["answer"]
    assert result["sources"][1]["url"] == jobs["habr-1"]["url"]
    assert result["sources"][-1]["id"] == "D50"
    prompt = fake.calls[-1][1]["content"]
    assert "Роль уже выбрана" in prompt and "[D50]" in prompt
    assert "Middle Backend 1" not in prompt
    broken = client.post("/ask", json=query).json()
    assert broken["answerMode"] == "data" and "999" not in broken["answer"]
    assert broken["vacancies"] == result["vacancies"]
    contradictory = client.post("/ask", json=query).json()
    assert contradictory["answerMode"] == "data" and "выбери" not in contradictory["answer"].lower()
    assert "[D50]" in contradictory["answer"] and contradictory["vacancies"] == result["vacancies"]
    detail = client.get("/api/v1/vacancies/habr-2").json()["skillCoverage"]
    assert detail["confirmed"] == ["SQL"] and detail["known"] == ["Git"] and detail["unknown"] == ["Python"]
    assert (detail["profile"], detail["verified"], detail["total"]) == (67, 33, 3)
    criterion = next(
        item for item in client.get("/api/v1/criteria/backend").json() if item["level"] == "Middle"
    )
    assert criterion["knowledge"]["withConfirmedTopic"] == 1
    assert [row["assessment"] for row in criterion["content"]] == ["measurable"] + [
        "no-evidence"
    ] * 4
    client.patch("/api/v1/profile", json={"claim": {**claim, "known": False}})
    assert client.post(start, json={}).status_code == 409
    study = {"question": "Какие навыки мне будет максимально полезно изучитт?"}
    advice = client.post("/ask", json=study).json()
    assert advice["answerMode"] == "rag" and "Backend" in advice["answer"]
    assert "Python — 2 из 3" in advice["answer"]
    assert all(text not in advice["answer"] for text in ("SQL", "Git", "QA"))
    assert "Python — 2 из 3" in fake.calls[-1][-1]["content"]
    explicit = client.post(
        "/ask", json={"question": "Какие навыки полезно изучить на Middle QA?"}
    ).json()
    assert "Middle" in explicit["answer"] and "Тест-дизайн" in explicit["answer"]
    assert "Python" not in explicit["answer"]
    with TestClient(client.app) as unselected:
        advice = unselected.post("/ask", json=study).json()
        assert "Выбери" in advice["answer"] or "Укажи роль" in advice["answer"]
        assert [source["id"] for source in advice["sources"]] == ["M01", "D51"]


def test_chat_generates_python_questions_from_document_without_keys(settings):
    settings = replace(settings, demo_fixtures=False)
    rows = [
        {
            "text": f"Вопрос {i} по Python",
            "area": "Исключения",
            "options": ["Один", "Два", "Три", "Четыре"],
            "answer": i,
            "sourceId": "D40",
        }
        for i in range(3)
    ]
    fake = FakeClient([json.dumps(rows), REFUSAL, "Почему блестит снег?"])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    result = client.post(
        "/ask", json={"question": "Составь вопросы для проверки навыка Python?"}
    ).json()
    assert all(item["text"] in result["answer"] for item in rows)
    assert result["answer"].count("[D40]") == 3
    assert result["sources"][0]["id"] == "D40"
    assert result["sources"][0]["url"].startswith("https://docs.python.org/")
    assert result["skillId"] == "python"
    assert result["answerMode"] == "rag"
    assert "options" not in result and "questions" not in result
    fallback = client.post("/ask", json={"question": "Придумай вопросы про снег."}).json()
    assert fallback == {"answer": "Почему блестит снег?", "sources": [], "answerMode": "model"}


def test_personal_ai_attempt_is_verified_resumable_and_private(settings):
    settings = replace(settings, demo_fixtures=False)
    generated = [
        {"text": f"Вопрос {i} по Python", "area": "Исключения",
         "options": ["Один", "Два", "Три", "Четыре"], "answer": i, "sourceId": "D40"}
        for i in range(3)
    ]
    raw = json.dumps(generated)
    new_questions = [
        "Что создаёт выражение {} в Python?",
        "Как получить только общие элементы двух множеств?",
        "Почему преобразование списка в set уменьшило число элементов?",
    ]
    repeated = json.dumps([{**item, "sourceId": "D48"} for item in generated])
    replacement = json.dumps([
        {**item, "text": text, "sourceId": "D48", "area": "Множества"}
        for item, text in zip(generated, new_questions, strict=True)
    ])
    fake = FakeClient([
        raw, "[0, -1, 2]", raw, "[0, 1, 2]", repeated, repeated, repeated, replacement, "[0, 1, 2]"
    ])
    app = create_app(settings, rag=RagService(settings, client=fake))
    client = TestClient(app)
    route = "/api/v1/checks/ai-attempts"
    client.patch("/api/v1/profile", json={"roleId": "analyst"})
    payload = {"skillId": "python"}
    assert client.post(route, json=payload).status_code == 409
    assert fake.calls == []
    client.patch("/api/v1/profile", json={"claim": {"id": "python", "known": True}})
    assert client.post(route, json=payload).status_code == 502
    assert client.get("/api/v1/profile").json()["attempts"] == []
    started = client.post(route, json=payload)
    assert started.status_code == 201
    attempt = started.json()
    assert attempt["generated"] and len(attempt["questions"]) == 3
    assert all(len(question["options"]) == 5 and "answer" not in question for question in attempt["questions"])
    assert '"answer":' not in fake.calls[-1][1]["content"]
    assert attempt["sources"][0]["id"] == "D40"
    assert client.post(route, json=payload).json()["id"] == attempt["id"]
    assert len(fake.calls) == 4
    assert not any(item["id"] == attempt["checkId"] for item in client.get("/api/v1/editor/materials").json())
    path = f"/api/v1/attempts/{attempt['id']}"
    assert TestClient(app).get(path).status_code == 404
    for i, item in enumerate(generated):
        correct_option = item["options"][item["answer"]]
        index = attempt["questions"][i]["options"].index(correct_option)
        assert client.put(f"{path}/answers/{i}", json={"option": index}).is_success
    done = client.post(path + "/finish").json()
    assert done["result"]["correct"] == 3
    assert done["profile"]["evidence"][0]["skillId"] == "python"
    assert done["profile"]["attempts"][0]["generated"] is True
    assert client.post(route, json=payload).status_code == 422
    restarted = client.post(route, json=payload).json()
    assert restarted["id"] != attempt["id"]
    assert [item["text"] for item in restarted["questions"]] == new_questions
    assert restarted["sources"][0]["id"] == "D48"
    assert "Сравнить два похожих способа" in fake.calls[-2][1]["content"]
    assert generated[0]["text"] in fake.calls[-2][1]["content"]


def test_chat_retries_unverified_test_and_resumes_it(settings):
    settings = replace(settings, demo_fixtures=False)
    raw = json.dumps([
        {"text": f"Вопрос {i} по Python", "area": "Исключения",
         "options": ["Один", "Два", "Три", "Четыре"], "answer": i, "sourceId": "D40"}
        for i in range(3)
    ])
    fake = FakeClient([raw, "[0,-1,2]", raw, "[0,1,2]"])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    client.patch("/api/v1/profile", json={"roleId": "analyst"})
    route = "/api/v1/assistant"
    assert "attempt" not in client.post(route, json={"message": "Проверь меня по Python"}).json()
    assert not fake.calls
    client.patch("/api/v1/profile", json={"claim": {"id": "python", "known": True}})
    attempt = client.post(route, json={"message": "Хочу пройти тест по Python"}).json()["attempt"]
    assert len(attempt["questions"]) == 3
    assert all("answer" not in q for q in attempt["questions"])
    for message in ("Проверь меня по Python", "Дай тест по Python", "Составь вопросы по Python"):
        assert client.post(route, json={"message": message}).json()["attempt"]["id"] == attempt["id"]
    assert len(fake.calls) == 4
