"""Build public retrieval documents from the same datasets as the product."""

from __future__ import annotations

import json
from collections import Counter, defaultdict

from .. import catalog, market_skills
from ..vacancy_feed import job_is_stale
from .bm25 import Document
from .corpus import Corpus


def _vacancy_document(job: dict) -> Document:
    fields = [f"Вакансия {job['title']}", f"Компания {job['company']}"]
    role = catalog.get_role(job["roleId"])
    if role:
        fields.append(f"Роль {role['name']} ({role['id']})")
    for key, title in (("level", "Грейд"), ("region", "Регион"), ("format", "Формат работы")):
        if job.get(key):
            fields.append(f"{title} {job[key]}")
    if job.get("regions"):
        fields.append("Города объявления: " + ", ".join(job["regions"]))
    experience = job.get("experience") or {}
    minimum, maximum = experience.get("minMonths"), experience.get("maxMonths")
    if minimum == 0:
        fields.append("Опыт работы не требуется")
    elif minimum is not None:
        fields.append(f"Опыт работы от {minimum} месяцев")
    if maximum is not None:
        fields.append(f"Верхняя граница опыта {maximum} месяцев")
    labels = list(dict.fromkeys(market_skills.display_label(label) for label in market_skills.observed_labels(job)))
    if labels:
        fields.append("Найденные навыки: " + ", ".join(labels))
    fields.append(f"Объявление получено {job['fetched']}")
    return Document(f"DV-{job['id']}", job["title"], ". ".join(fields) + ".", {
        "kind": "vacancy", "subject": job["roleId"], "doc": job["source"],
        "url": job["url"], "version": job["snapshotVersion"],
    })


def _skill_documents(jobs: list[dict], version: str | None) -> list[Document]:
    market = market_skills.MarketSkills(jobs)
    totals = Counter(job["roleId"] for job in jobs)
    observations = defaultdict(list)
    for role_id, counts in market.counts.items():
        role = market.roles.get(role_id)
        if role:
            for skill_id, count in counts.items():
                observations[skill_id].append((role["name"], count, totals[role_id]))
    documents = []
    for skill_id, skill in market.skills.items():
        facts = [skill["description"]] if skill["description"] else []
        if skill["aliases"]:
            facts.append("Другие названия: " + ", ".join(skill["aliases"]) + ".")
        seen = observations[skill_id]
        if seen:
            facts.append("Упоминания в локальном снимке вакансий: " + "; ".join(
                f"{role} — {count} из {total}" for role, count, total in sorted(seen)
            ) + ".")
        else:
            roles = [role["name"] for role in catalog.ROLES if skill_id in role["skillIds"]]
            if roles:
                facts.append("Роли в каталоге: " + ", ".join(roles) + ".")
        documents.append(Document(f"DS-{skill_id}", f"Навык {skill['name']}", "\n".join(facts), {
            "kind": "skill", "subject": skill_id,
            "doc": "Снимок вакансий и каталог SalarySense" if seen else "Каталог SalarySense",
            "version": version if seen and version else "skills-v1",
        }))
    return documents


def _esco_documents() -> list[Document]:
    documents = []
    for role_id, occupation in catalog.ESCO["occupations"].items():
        role = catalog.get_role(role_id)
        if not role:
            continue
        skills = occupation["skills"]
        for start in range(0, len(skills), 12):
            labels = ", ".join(skill["title"] for skill in skills[start:start + 12])
            documents.append(Document(
                f"DE-{role_id}-{start // 12 + 1}",
                f"ESCO · {role['name']} / {occupation['title']}",
                f"{catalog.ESCO['attribution']} Основные навыки профессии в ESCO: {labels}.",
                {"kind": "esco", "subject": role_id, "doc": "European Commission · ESCO", "url": occupation["uri"],
                 "version": catalog.ESCO["version"]},
            ))
    return documents


def practice_documents(corpus: Corpus) -> tuple[Document, ...]:
    public = json.loads((catalog.SHARED_DATA / "practice_questions.json").read_text(encoding="utf-8"))
    documents = []
    for identifier, reference in corpus.by_id().items():
        if identifier not in public["sets"]:
            continue
        questions = "\n".join(f"• {question}" for question in public["sets"][identifier])
        documents.append(Document(f"DQ-{identifier.lower()}", f"Вопросы для самопроверки · {reference.title}",
                                  questions, {
            **reference.source, "kind": "practice", "subject": reference.source["skillId"],
            "referenceId": identifier, "doc": "Открытые вопросы SalarySense",
            "section": reference.title, "version": public["version"],
        }))
    return tuple(documents)


def market_documents(jobs: list[dict], version: str | None) -> list[Document]:
    active = [job for job in jobs if job["mode"] == "live" and job["status"] == "active" and not job_is_stale(job)]
    return [*(_vacancy_document(job) for job in active), *_skill_documents(active, version), *_esco_documents()]
