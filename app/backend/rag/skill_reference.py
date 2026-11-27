"""Fetch a versioned Wikipedia excerpt for a catalog skill without a local note."""

from __future__ import annotations

import json
from functools import lru_cache
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from ..market_skills import key
from .answer import RagUnavailable
from .bm25 import Document, Hit

LICENSE = "https://creativecommons.org/licenses/by-sa/4.0/"
PAGE_TITLES = {
    "html и css": ("en", "CSS"),
    "cicd": ("en", "CI/CD"),
    "ci/cd": ("en", "CI/CD"),
    "rest api": ("en", "REST"),
    "sql": ("en", "SQL"),
    "тест-дизайн": ("ru", "Тест-дизайн"),
    "информационнаябезопасность": ("ru", "Информационная безопасность"),
    "защитаинформации": ("ru", "Защита информации"),
    "siem": ("en", "Security information and event management"),
    "apachekafka": ("en", "Apache Kafka"),
    "apache kafka": ("en", "Apache Kafka"),
    "linux": ("en", "Linux"),
    "docker": ("en", "Docker (software)"),
    "java": ("en", "Java (programming language)"),
    "python": ("en", "Python (programming language)"),
    "go": ("en", "Go (programming language)"),
    "golang": ("en", "Go (programming language)"),
    "rust": ("en", "Rust (programming language)"),
    "r": ("en", "R (programming language)"),
    "swift": ("en", "Swift (programming language)"),
    "php": ("en", "PHP"),
    "lua": ("en", "Lua (programming language)"),
    "git": ("en", "Git"),
    "selenium": ("en", "Selenium (software)"),
    "playwright": ("en", "Playwright (software)"),
    "redis": ("en", "Redis"),
    "postman": ("en", "Postman (software)"),
    "kotlin": ("en", "Kotlin (programming language)"),
    "анализугроз": ("en", "Threat modeling"),
    "моделирование угроз": ("en", "Threat modeling"),
    "управление доступом": ("en", "Access control"),
    "управлениепроектами": ("ru", "Управление проектами"),
    "доступность": ("en", "Web accessibility"),
    "тестированиеapi": ("en", "API testing"),
    "тестирование api": ("en", "API testing"),
    "функциональноетестирование": ("ru", "Функциональное тестирование"),
    "нагрузочноетестирование": ("ru", "Нагрузочное тестирование"),
    "ручное тестирование": ("en", "Manual testing"),
    "ручноетестирование": ("en", "Manual testing"),
    "тестированиепо": ("ru", "Тестирование программного обеспечения"),
    "тестирование по": ("ru", "Тестирование программного обеспечения"),
    "тестированиемобильныхприложений": ("en", "Mobile application testing"),
    "тестирование мобильных приложений": ("en", "Mobile application testing"),
    "разработкатесткейсов": ("en", "Test case"),
    "разработка тест-кейсов": ("en", "Test case"),
    "автоматизациятестирования": ("en", "Test automation"),
    "автоматизация тестирования": ("en", "Test automation"),
    "вёрстка": ("en", "CSS"),
    "управление поставкой": ("en", "Continuous delivery"),
    "наставничество": ("en", "Mentorship"),
    "прототипирование": ("en", "Software prototyping"),
    "продуктовые гипотезы": ("en", "Lean startup"),
    "оценка моделей": ("en", "Cross-validation (statistics)"),
    "ngfw": ("en", "Next-generation firewall"),
    "ids": ("en", "Intrusion detection system"),
    "firewall": ("en", "Firewall (computing)"),
    "bash": ("en", "Bash (Unix shell)"),
    "soap": ("en", "SOAP"),
    "django": ("en", "Django (web framework)"),
    "agile": ("en", "Agile software development"),
    "devops": ("en", "DevOps"),
    "redux": ("en", "Redux (JavaScript library)"),
    "sentry": ("en", "Sentry (software)"),
    "базыданных": ("ru", "База данных"),
    "restfulapi": ("en", "REST"),
    "анализданных": ("ru", "Анализ данных"),
    "powerbi": ("en", "Microsoft Power BI"),
    "power bi": ("en", "Microsoft Power BI"),
    "a/bтестирование": ("en", "A/B testing"),
    "springboot": ("en", "Spring Framework"),
    "a/b-тестирование": ("en", "A/B testing"),
    "построениекоманды": ("en", "Team building"),
    "figmadesign": ("en", "Figma"),
    "androidstudio": ("en", "Android Studio"),
    "terraform": ("en", "Terraform (software)"),
    "ansible": ("en", "Ansible (software)"),
    "kubernetes": ("en", "Kubernetes"),
}


@lru_cache(maxsize=256)
def _lookup(language: str, title: str) -> dict | None:
    host = f"https://{language}.wikipedia.org"
    query = urlencode(
        {
            "action": "query",
            "format": "json",
            "formatversion": "2",
            "redirects": "1",
            "prop": "extracts|revisions|pageprops",
            "ppprop": "disambiguation",
            "explaintext": "1",
            "exintro": "1",
            "exchars": "1800",
            "rvprop": "ids",
            "titles": title,
        }
    )
    request = Request(
        f"{host}/w/api.php?{query}",
        headers={"User-Agent": "SalarySense/0.1 (local educational RSS reader)"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            raw = response.read(128_001)
        if len(raw) > 128_000:
            return None
        payload = json.loads(raw)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise RagUnavailable("Справочник временно недоступен.") from None
    except (OSError, ValueError):
        raise RagUnavailable("Справочник временно недоступен.") from None
    if not isinstance(payload, dict) or "error" in payload:
        raise RagUnavailable("Справочник вернул неполный ответ.")
    result = payload.get("query")
    pages = result.get("pages") if isinstance(result, dict) else None
    if not isinstance(pages, list) or len(pages) != 1:
        return None
    meta = pages[0]
    if not isinstance(meta, dict) or meta.get("ns") != 0 or "missing" in meta:
        return None
    if "disambiguation" in (meta.get("pageprops") or {}):
        return None
    excerpt = meta.get("extract")
    revisions = meta.get("revisions") or [{}]
    revision = str(revisions[0].get("revid") or "")
    canonical = meta.get("title")
    if not isinstance(excerpt, str) or len(excerpt.split()) < 55 or not revision.isdecimal():
        return None
    if not isinstance(canonical, str) or not canonical.strip():
        return None
    return {
        "title": canonical,
        "fragment": excerpt,
        "version": f"Wikipedia {language} · {revision}",
        "url": f"{host}/w/index.php?oldid={revision}",
        "licenseUrl": LICENSE,
        "id": f"W{revision}",
    }


def find_skill_reference(skill: str, skill_id: str) -> Hit | None:
    language, title = PAGE_TITLES.get(
        key(skill),
        ("ru" if any("а" <= char <= "я" for char in key(skill)) else "en", skill),
    )
    note = _lookup(language, title)
    if not note:
        return None
    source = {**note, "skillId": skill_id, "topic": skill_id}
    return Hit(Document(note["id"], note["title"], note["fragment"], source), 1, {})
