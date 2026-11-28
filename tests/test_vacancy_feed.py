"""Importer and HTTP contract for the real market mode."""

import io
import json
from dataclasses import replace
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app.backend import vacancy_feed as feed
from app.backend.market_skills import skill_id
from app.backend.server import create_app

VACANCY = {
    "id": "42ee20e7-9d1a-4498-8899-fef9d52fb347",
    "job-name": "Frontend-разработчик",
    "company": {"name": "Компания из теста", "email": "private@example.org"},
    "region": {"name": "г. Москва"},
    "schedule": "Удаленная работа",
    "creation-date": "2026-11-20T12:00:00",
    "vac_url": "http://trudvsem.ru/vacancy/card/employer/test-id?tracking=example",
    "salary_min": "150000",
    "salary_max": "200000",
    "currency": "«руб.»",
    "contact_person": "Личное имя",
}


def test_habr_catalog_counts_tags_and_live_app_has_no_demo(settings, tmp_path, monkeypatch):
    def item(number, city, country, tags):
        return ElementTree.fromstring(f"""
            <item>
              <title>Требуется «Frontend Developer» ({city}, от 180 000 до 220 000 ₽)</title>
              <description>Компания «Работодатель» ищет специалиста на вакансию «Frontend Developer».
                {city} ({country}). Можно удалённо. Требуемые навыки: {tags}.
              </description>
              <author>Работодатель</author>
              <guid>{number}</guid>
              <link>https://career.habr.com/vacancies/{number}</link>
              <pubDate>Fri, 27 Nov 2026 15:32:35 +0300</pubDate>
            </item>
        """)

    items = [
        item(1, "Москва", "Россия", "#React, #reactjs, #Docker, #middle"),
        item(2, "Москва", "Россия", "#Docker, #TypeScript"),
        item(3, "Белград", "Сербия", "#React"),
    ]
    requested_pages = []

    def fetch(_, page=None, specialty=None):
        if specialty:
            return []
        if page:
            requested_pages.append(page)
            return [items[1], item(4, "Москва", "Россия", "#TypeScript")]
        return items

    monkeypatch.setattr(feed, "_fetch_habr", fetch)
    monkeypatch.setattr(feed.time, "sleep", lambda _: None)
    path = tmp_path / "live.json"
    assert feed.refresh_habr(path, pages=2) == 3
    assert requested_pages == [2]
    with TestClient(create_app(replace(settings, vacancy_snapshot_path=path, demo_fixtures=False))) as client:
        bootstrap = client.get("/api/v1/bootstrap").json()
        assert bootstrap["snapshot"]["source"] == "Хабр Карьера"
        assert bootstrap["profile"]["roleId"] is None
        assert bootstrap["profile"]["attempts"] == []
        assert len(bootstrap["checks"]) == 5
        role = next(role for role in bootstrap["roles"] if role["id"] == "frontend")
        docker = skill_id("Docker")
        assert role["skillIds"][0] == docker
        assert role["skillCounts"] == {docker: 2, "react": 1, "typescript": 2}
        assert client.get("/api/v1/market?roleId=frontend&mode=demo").status_code == 400
        assert client.get("/api/v1/vacancies/frontend-1").status_code == 404
        claim = {"roleId": "frontend", "claim": {"id": docker, "rank": 1}}
        assert client.patch("/api/v1/profile", json=claim).status_code == 200
        market = client.get("/api/v1/market?region=Москва&format=Удалённо").json()
        assert market["active"] == 3
        assert market["jobs"][0]["matchedListedSkills"] == ["Docker"]
        assert market["jobs"][0]["match"]["profile"] is None
        assert market["salary"]["median"] is None
        assert market["salary"]["published"] == {
            "count": 3, "period": None, "tax": None, "currency": "RUB",
            "median": 200_000, "min": 180_000, "max": 220_000,
        }


def test_imported_snapshot_is_separate_and_has_no_inferred_terms(settings, tmp_path, monkeypatch):
    path = tmp_path / "vacancies.json"
    monkeypatch.setattr(feed.time, "sleep", lambda _: None)
    monkeypatch.setattr(feed, "ROLE_TERMS", {"frontend": ("frontend", "фронтенд")})
    urls = []

    def reply(request, timeout):
        urls.append(request.full_url)
        rows = [
            VACANCY,
            {**VACANCY, "job-name": "Менеджер ресторана"},
            {**VACANCY, "vac_url": "https://trudvsem.ru@evil.test/vacancy/card/test-id"},
        ]
        return io.BytesIO(
            json.dumps(
                {
                    "status": "200",
                    "results": {"vacancies": [{"vacancy": row} for row in rows]},
                }
            ).encode()
        )

    monkeypatch.setattr(feed, "urlopen", reply)
    assert feed.refresh(path, pages=2) == 1
    assert len(urls) == 2
    assert all("limit=100" in url and "offset=" not in url for url in urls)
    assert "private@example.org" not in path.read_text(encoding="utf-8")
    assert "contact_person" not in path.read_text(encoding="utf-8")
    client = TestClient(create_app(replace(settings, vacancy_snapshot_path=path)))
    demo = client.get("/api/v1/market?roleId=frontend").json()
    assert demo["source"]["mode"] == "demo"
    live_url = "/api/v1/market?roleId=frontend&mode=live"
    live = client.get(f"{live_url}&region=Москва&format=Удалённо").json()
    assert live["active"] == 1
    assert live["source"]["url"] == "https://trudvsem.ru/"
    assert live["salary"]["incompatible"] == 1
    assert live["salary"]["median"] is None
    assert live["salary"]["published"]["currency"] == "RUB"
    assert live["salary"]["published"]["median"] == 175_000
    assert client.get(f"{live_url}&region=Казань").json()["status"] == "empty"
    job = live["jobs"][0]
    assert job["match"]["profile"] is None and job["match"]["verified"] is None
    route = f"/api/v1/vacancies/{job['id']}"
    detail = client.get(route).json()
    assert detail["url"] == "https://trudvsem.ru/vacancy/card/employer/test-id"
    assert detail["salary"] == {
        "min": 150000,
        "max": 200000,
        "currency": "RUB",
        "tax": None,
        "period": None,
    }
    assert client.post(f"{route}/letter", json={"facts": []}).status_code == 200
    assert client.get("/api/v1/vacancies/unknown").status_code == 404


def test_import_keeps_distinct_sources_and_extracts_description_skills(settings, tmp_path):
    path = tmp_path / "vacancies.json"
    habr = feed._snapshot_source(feed.HABR_SOURCE, feed.HABR_URL, "habr")
    trud = feed._snapshot_source(feed.SOURCE, feed.SOURCE_URL, "trudvsem")
    entry = {**VACANCY, "duty": "<p>Работа с React и TypeScript.</p><script>Docker</script>",
             "requirements": "Связь: mail@example.org"}
    work_job = feed._normalize(entry, trud)
    habr_job = {**work_job, "id": "habr-123", "source": feed.HABR_SOURCE}
    assert feed._update_source(path, habr, {habr_job["id"]: habr_job}) == 1
    work_job["descriptionSkills"] = feed.SkillMentions([]).find(work_job["description"])
    assert feed._update_source(path, trud, {work_job["id"]: work_job}) == 2
    source, jobs = feed.load_snapshot(path)
    assert set(jobs) == {habr_job["id"], work_job["id"]}
    assert {provider["source"] for provider in source["providers"]} == {feed.HABR_SOURCE, feed.SOURCE}
    client = TestClient(create_app(replace(settings, vacancy_snapshot_path=path)))
    route = f"/api/v1/vacancies/{work_job['id']}"
    assert "description" not in client.get(route).json()
    description = client.get(route + "/description").json()
    assert description["skills"] == ["React", "TypeScript"]
    assert "<p>" not in description["text"] and "Docker" not in description["text"]
    assert "mail@example.org" not in description["text"]


def test_failed_refresh_preserves_snapshot_and_old_records_are_stale(
    settings, tmp_path, monkeypatch
):
    path = tmp_path / "vacancies.json"
    real_fetch = feed._fetch_page
    monkeypatch.setattr(feed.time, "sleep", lambda _: None)
    monkeypatch.setattr(feed, "ROLE_TERMS", {"frontend": ("frontend",)})
    monkeypatch.setattr(feed, "_fetch_page", lambda *_: [VACANCY])
    assert feed.refresh(path, pages=1) == 1
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["source"]["date"] = "2021-04-01"
    previous_snapshot = json.dumps(payload)
    path.write_text(previous_snapshot, encoding="utf-8")

    def unavailable(request, timeout):
        raise OSError("source offline")

    monkeypatch.setattr(feed, "urlopen", unavailable)

    # Exercise a failure after a successful page as well as an existing snapshot.
    def second_page_fails(term, offset):
        return [VACANCY] * feed.PAGE_SIZE if offset == 0 else real_fetch(term, offset)

    monkeypatch.setattr(feed, "_fetch_page", second_page_fails)
    with pytest.raises(feed.FeedError, match="недоступен"):
        feed.refresh(path, pages=2)
    assert path.read_text(encoding="utf-8") == previous_snapshot
    monkeypatch.setattr(feed, "_fetch_page", lambda *_: [])
    with pytest.raises(feed.FeedError, match="не вернул вакансий"):
        feed.refresh(path, pages=1)
    assert path.read_text(encoding="utf-8") == previous_snapshot
    client = TestClient(create_app(replace(settings, vacancy_snapshot_path=path)))
    result = client.get("/api/v1/market?roleId=frontend&mode=live").json()
    assert result["source"]["stale"] is True
    assert (result["active"], result["stale"], result["salary"]["eligible"]) == (0, 1, 0)
    route = f"/api/v1/vacancies/{result['jobs'][0]['id']}"
    assert client.get(route).json()["status"] == "stale"


def test_unreadable_snapshot_is_reported_as_unavailable(settings, tmp_path):
    path = tmp_path / "vacancies.json"
    path.write_text('{"schema": 1, "source": {"date": "invalid"}}', encoding="utf-8")
    client = TestClient(create_app(replace(settings, vacancy_snapshot_path=path)))
    assert (
        client.get("/api/v1/market?roleId=frontend&mode=live").json()["status"]
        == "source-unavailable"
    )
