"""Normalize vacancy tags and count distinct postings by role and skill."""

from __future__ import annotations

from collections import Counter
from hashlib import sha256
from unicodedata import normalize

from . import catalog

ALIASES = {
    "html": "html-css",
    "css": "html-css",
    "react.js": "react",
    "reactjs": "react",
    "postgresql": "sql",
    "postgres": "sql",
    "cicd": "ci",
    "rest": "api",
    "http": "api",
    "gitlab ci": "ci",
    "js": "javascript",
    "ts": "typescript",
}
LABELS = {
    "информационнаябезопасность": "Информационная безопасность",
    "апачкафка": "Apache Kafka",
    "apachekafka": "Apache Kafka",
    "управлениепроектами": "Управление проектами",
    "защитаинформации": "Защита информации",
    "тестированиеapi": "Тестирование API",
    "функциональноетестирование": "Функциональное тестирование",
    "нагрузочноетестирование": "Нагрузочное тестирование",
    "тестированиемобильныхприложений": "Тестирование мобильных приложений",
    "анализугроз": "Анализ угроз",
    "тестированиепо": "Тестирование ПО",
    "androidstudio": "Android Studio",
    "figmadesign": "Figma",
    "powerbi": "Power BI",
    "a/bтестирование": "A/B-тестирование",
    "анализданных": "Анализ данных",
    "базыданных": "Базы данных",
    "разработкатесткейсов": "Разработка тест-кейсов",
    "ручноетестирование": "Ручное тестирование",
    "автоматизациятестирования": "Автоматизация тестирования",
}


def key(value: str) -> str:
    return " ".join(normalize("NFKC", value).casefold().replace("ё", "е").split())


CATALOG_KEYS = {
    key(skill["name"]): skill_id for skill_id, skill in catalog.SKILLS.items()
} | ALIASES


def skill_id(label: str) -> str:
    normalized = key(display_label(label))
    return CATALOG_KEYS.get(normalized) or f"market-{sha256(normalized.encode()).hexdigest()[:16]}"


def display_label(label: str) -> str:
    return LABELS.get(key(label), label)


def observed_labels(job: dict) -> list[str]:
    return [*job.get("listedSkills", []), *job.get("descriptionSkills", [])]


class MarketSkills:
    def __init__(self, jobs: list[dict]) -> None:
        self.skills = dict(catalog.SKILLS)
        self.counts: dict[str, Counter[str]] = {}
        for job in jobs:
            if job["status"] != "active":
                continue
            tags = {}
            for label in observed_labels(job):
                identifier = skill_id(label)
                tags[identifier] = label
                self.skills.setdefault(
                    identifier,
                    {
                        "id": identifier,
                        "name": display_label(label),
                        "aliases": [],
                        "description": "",
                        "group": "В вакансиях",
                    },
                )
            self.counts.setdefault(job["roleId"], Counter()).update(tags.keys())
        self.roles = {}
        for role in catalog.ROLES:
            counts = self.counts.get(role["id"], Counter())
            ids = set(role["skillIds"]) | counts.keys()
            self.roles[role["id"]] = {
                **role,
                "catalog": "По вакансиям" if counts else "Базовый каталог",
                "skillIds": sorted(
                    ids, key=lambda skill: (-counts[skill], key(self.skills[skill]["name"]), skill)
                ),
                "skillCounts": dict(counts),
            }
