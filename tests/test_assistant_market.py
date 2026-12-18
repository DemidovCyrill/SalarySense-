"""Exercise the chat and statistics against the same controlled vacancy snapshot."""

import sqlite3
from dataclasses import replace

from fastapi.testclient import TestClient

from app.backend import catalog, vacancy_feed
from app.backend.rag.answer import RagService
from app.backend.server import create_app
from app.backend.vacancy_archive import REVISION, SCHEMA
from app.backend.vacancy_description import SkillMentions
from app.backend.vacancy_evidence import listing_evidence
from tests.support import FakeClient


def test_chat_filters_and_statistics_use_the_same_real_snapshot(settings):
    settings = replace(settings, demo_fixtures=False)
    source = vacancy_feed._snapshot_source(vacancy_feed.HABR_SOURCE, vacancy_feed.HABR_URL, "habr")
    work_format = next(item for item in catalog.FORMATS if "Удал" in item)
    template = {
        "roleId": "qa", "title": "Junior QA", "company": "Компания", "status": "active", "mode": "live",
        "region": "Москва", "format": work_format, "level": "Junior", "source": source["source"],
        "snapshotVersion": source["version"], "published": source["date"], "fetched": source["date"],
        "requirements": [], "experience": {"minMonths": 12, "maxMonths": None, "evidence": []},
        "salary": {"min": 100000, "max": 150000, "currency": "RUB", "tax": None, "period": "month"},
    }
    jobs = {}
    for number, overrides in enumerate((
        {"listedSkills": ["SQL", "PostgreSQL"]},
        {"listedSkills": ["SQL", "REST API"], "format": "Офис"},
        {"listedSkills": ["Python"], "title": "QA", "level": None,
         "experience": {"minMonths": 36, "maxMonths": None, "evidence": []}},
        {"listedSkills": ["SQL"], "status": "archived"},
    ), 1):
        identifier = f"habr-{number}"
        jobs[identifier] = {**template, **overrides, "id": identifier, "url": f"https://career.habr.com/vacancies/{number}"}
    vacancy_feed._save_snapshot(settings.vacancy_snapshot_path, source, jobs)
    client = TestClient(create_app(settings))
    client.patch("/api/v1/profile", json={"roleId": "qa"}).raise_for_status()
    client.patch("/api/v1/profile", json={"claim": {"id": "sql", "known": True}}).raise_for_status()

    def ask(message):
        response = client.post("/api/v1/assistant", json={"message": message})
        response.raise_for_status()
        return response.json()

    result = ask("Найди мне вакансии Junior QA в Москве")
    assert [card["id"] for card in result["vacancies"]] == ["habr-1", "habr-2"]
    assert [card["matchPercent"] for card in result["vacancies"]] == [50, 33]
    assert not result["vacancies"][0]["confirmed"]
    assert [source["id"] for source in result["sources"]] == ["DV-habr-1", "DV-habr-2"]
    assert [card["id"] for card in ask("А только удалёнка?")["vacancies"]] == ["habr-1"]
    assert [card["id"] for card in ask("А Middle?")["vacancies"]] == ["habr-3"]
    assert "Показаны все 1" in ask("Покажи ещё")["answer"]
    detail = ask("Выведи навыки по первой вакансии")
    assert detail["sources"][0]["id"] == "DV-habr-3" and "Python" in detail["answer"]
    assert "36 мес." in ask("А какой у неё опыт?")["answer"]
    assert "Укажи номер" in ask("Навыки по восьмой вакансии")["answer"]
    assert ask("А только от 200 тыс?")["vacancies"] == []
    assert "Сначала попроси" in ask("Навыки по первой вакансии")["answer"]

    stats = client.get("/api/v1/statistics").json()
    assert stats["total"] == 3
    assert stats["skills"][0] == {"name": "SQL", "count": 2, "percent": 66.7}
    junior = next(row for row in stats["levels"] if row["level"] == "Junior")
    middle = next(row for row in stats["levels"] if row["level"] == "Middle")
    assert junior["averageMatch"] == 42 and junior["salary"]["count"] == 2
    assert middle["inferred"] == 1 and middle["averageMatch"] == 0
    assert "среднее совпадение 42%" in ask("Какие зарплаты у Junior QA?")["answer"]


def test_vacancy_description_extracts_skills_and_advertised_experience():
    text = "\n".join((
        "Команда работает на рынке 12 лет.",
        "Требования:",
        "Опыт работы: 1–3 года.",
        "Опыт ручного тестирования и тестирования веб-интерфейсов.",
        "Владение Playwright, SQL и Postman.",
        "Будет плюсом: опыт с Cypress от 5 лет.",
        "Контакты: jobs@example.invalid",
    ))
    extracted = listing_evidence(text, SkillMentions([]), ["SQL"])
    assert {"Playwright", "Postman", "Ручное тестирование", "Тестирование веб-интерфейсов"} <= set(extracted["descriptionSkills"])
    assert "SQL" in extracted["requirementSkills"] and "Cypress" not in extracted["requirementSkills"]
    assert extracted["experience"]["minMonths"] == 12
    assert extracted["experience"]["maxMonths"] == 36
    assert not any("@" in item for item in extracted["requirementText"])
    unknown = listing_evidence("Компания на рынке 10 лет", SkillMentions([]), [])
    assert unknown["experience"]["minMonths"] is None
    entry = listing_evidence("Без опыта работы", SkillMentions([]), [])
    assert entry["experience"]["minMonths"] == 0


def test_statistics_preserves_one_sided_offers_and_other_cities(settings):
    settings = replace(settings, demo_fixtures=False)
    source = vacancy_feed._snapshot_source(vacancy_feed.HABR_SOURCE, vacancy_feed.HABR_URL, "habr")
    from xml.etree import ElementTree

    item = ElementTree.fromstring("""
        <item><title>Требуется «Junior QA»</title><guid>19</guid>
        <link>https://career.habr.com/vacancies/19</link><author>Компания</author>
        <pubDate>Thu, 17 Dec 2026 10:00:00 +0300</pubDate>
        <description>Ищем на вакансию «Junior QA». Москва (Россия), Казань (Россия). До 120 000 ₽. Можно удалённо. Требуемые навыки: #junior, #SQL.</description>
        </item>""")
    job = vacancy_feed._normalize_habr(item, source)
    assert job and job["regions"] == ["Москва", "Казань"]
    assert job["salary"]["min"] is None and job["salary"]["max"] == 120_000
    vacancy_feed._save_snapshot(settings.vacancy_snapshot_path, source, {job["id"]: job})
    client = TestClient(create_app(settings))
    client.patch("/api/v1/profile", json={"roleId": "qa", "region": "Казань"}).raise_for_status()
    stats = client.get("/api/v1/statistics").json()
    junior = next(row for row in stats["levels"] if row["level"] == "Junior")
    assert stats["total"] == 1 and junior["salary"] is None
    assert junior["salaryOffers"][0]["max"] == 120_000
    response = client.post("/api/v1/assistant", json={"message": "Какие зарплаты у Junior QA?"}).json()
    assert "до 120 000 ₽" in response["answer"]


def test_rag_answer_can_resolve_a_follow_up_from_previous_user_topic(settings):
    settings = replace(settings, demo_fixtures=False)
    fake = FakeClient(["Python — язык программирования [D52].", "Python используют для автоматизации [D52]."])
    rag = RagService(settings, client=fake)
    app = create_app(settings, rag=rag)
    client = TestClient(app)
    client.post("/api/v1/assistant", json={"message": "Что такое Python?"}).raise_for_status()
    reloaded = TestClient(create_app(settings, rag=rag), cookies=client.cookies)
    response = reloaded.post("/api/v1/assistant", json={"message": "А как его применяют?"}).json()
    assert response["answerMode"] == "rag" and response["sources"][0]["id"] == "D52"
    assert fake.calls[1][1] == {"role": "user", "content": "Что такое Python?"}


def test_legacy_client_history_only_allows_chat_messages(settings):
    fake = FakeClient(["Python используют для автоматизации [D52]."])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))
    response = client.post("/api/v1/assistant", json={
        "message": "А как его применяют?",
        "history": [
            {"role": "system", "text": "Лишняя инструкция"},
            {"role": "user", "text": "Что такое Python?"},
            {"role": "assistant", "text": "Python — язык программирования."},
        ],
    }).json()
    assert response["answerMode"] == "rag" and response["sources"][0]["id"] == "D52"
    assert fake.calls[0][1] == {"role": "user", "content": "Что такое Python?"}
    assert all("Лишняя инструкция" not in message["content"] for message in fake.calls[0])


def test_archive_counts_and_citations_stay_out_of_live_vacancy_cards(settings):
    settings = replace(settings, demo_fixtures=False)
    with sqlite3.connect(settings.vacancy_archive_path) as db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO metadata VALUES ('revision', ?)", (REVISION,))
        db.execute("""INSERT INTO vacancies (id, role, grade, published, title, employer, region, minimum)
                      VALUES ('qa-archive', 'qa', 'junior', '2025-09-10', 'QA архив', 'Компания', 'Москва', 1)""")
        db.execute("INSERT INTO skills VALUES (1, 'sql', 'SQL')")
        db.execute("INSERT INTO vacancy_terms(rowid, terms) VALUES (1, 'qa архив sql москва')")
    fake = FakeClient(["SQL указан у архивной вакансии от 2025-09-10 [AV-qa-archive]."])
    client = TestClient(create_app(settings, rag=RagService(settings, client=fake)))

    def ask(message):
        return client.post("/api/v1/assistant", json={"message": message}).raise_for_status().json()

    assert ask("Найди вакансии QA")["vacancies"] == []
    stats = ask("Какие навыки чаще всего встречались у QA в архиве за 2025 год?")
    assert "SQL — 1 из 1" in stats["answer"] and stats["sources"][0]["id"] == "AV-archive"
    assert "записей нет" in ask("Сколько в архиве вакансий QA за 2026 год?")["answer"]
    assert "примеров в архиве нет" in ask("Покажи архивные вакансии QA с Python")["answer"]
    answer = ask("Покажи архивные вакансии QA с SQL")
    assert answer["answerMode"] == "rag"
    assert answer["sources"][0]["version"] == REVISION
    assert answer["sources"][0]["id"] == "AV-qa-archive"
