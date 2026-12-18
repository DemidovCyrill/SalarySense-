import json

from app.backend.career_feed import listing_links, normalize_company_posting
from app.backend.vacancy_description import SkillMentions


def test_yandex_posting_uses_only_russian_locations_and_advertised_facts():
    url = "https://yandex.ru/jobs/vacancies/qa-engineer-12345"
    links = f'<a href="{url}?utm_source=test">QA</a><a href="https://example.test/jobs/vacancies/qa-12345">Ложный домен</a>'
    assert listing_links(links, "yandex") == [url]
    raw = {
        "@type": "JobPosting", "title": "QA Engineer", "identifier": {"value": "12345"},
        "datePosted": "2026-12-17", "description": "<p>Тестирование API</p>",
        "qualifications": "<li>Опыт работы от 2 лет</li><li>Playwright и Python</li>",
        "jobLocation": [{"address": {"addressCountry": "BY", "addressLocality": "Минск"}},
                        {"address": {"addressCountry": "RU", "addressLocality": "Москва"}}],
        "baseSalary": {"currency": "RUB", "value": {"unitText": "MONTH", "maxValue": 165000}},
    }
    html = f'<script type="application/ld+json">{json.dumps(raw)}</script>'
    source = {"source": "Яндекс", "date": "2026-12-17", "version": "test"}
    job = normalize_company_posting(html, url, "yandex", source, SkillMentions([]))
    assert job and job["regions"] == ["Москва"] and job["salary"]["max"] == 165000
    assert job["experience"]["minMonths"] == 24 and "Playwright" in job["requirementSkills"]
    assert "description" not in job
    assert normalize_company_posting(html, url + "6", "yandex", source, SkillMentions([])) is None


def test_selectel_page_metadata_provides_city_and_role():
    url = "https://selectel.ru/careers/all/vacancy/2172/"
    data = [
        {"id": 1, "title": 2, "cities": 3, "detailed_desc": 6, "tag": 7, "is_remote_available": 9, "published_at": 10},
        2172, "Старший специалист по управлению уязвимостями", [4], {"name": 5}, "Санкт-Петербург",
        "<p>Владение Linux, Kubernetes и Git.</p>", {"name": 8}, "sec", False, "2026-12-17",
    ]
    html = f'<script type="application/json" id="__NUXT_DATA__">{json.dumps(data)}</script>'
    assert listing_links(f'<a href="{url}">Вакансия</a>', "selectel") == [url]
    job = normalize_company_posting(html, url, "selectel", {"source": "Selectel", "date": "2026-12-17", "version": "test"}, SkillMentions([]))
    assert job and job["roleId"] == "security" and "Kubernetes" in job["descriptionSkills"]
    assert job["salary"] is None and job["region"] == "Санкт-Петербург"
