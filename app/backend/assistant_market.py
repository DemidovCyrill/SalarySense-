"""Deterministic job selection and market statistics for the assistant."""

from __future__ import annotations

import re
from collections import Counter
from statistics import mean

from . import catalog, knowledge_market, model
from .market_skills import display_label, key, observed_labels, skill_id
from .rag.text import query_terms


def job_level(job: dict) -> tuple[str | None, str | None]:
    metadata = job.get("level")
    if metadata in catalog.LEVELS:
        return metadata, "published"
    title = key(job["title"])
    for level in reversed(catalog.LEVELS):
        if any(knowledge_market._contains(title, name) for name in knowledge_market.LEVEL_NAMES[level.casefold()]):
            return level, "published"
    minimum = (job.get("experience") or {}).get("minMonths")
    if minimum is None:
        return None, None
    return ("Junior" if minimum < 24 else "Middle" if minimum < 60 else "Senior"), "experience"


def vacancy_skills(job: dict) -> dict[str, str]:
    skills = {}
    for label in observed_labels(job):
        identifier = skill_id(label)
        skills.setdefault(identifier, catalog.SKILLS.get(identifier, {}).get("name", display_label(label)))
    skills.update({row["id"]: row["skill"] for row in job.get("requirements", [])})
    return skills


def fit(job: dict, skills: dict[str, str], profile: dict, confirmed: set[str]) -> dict:
    known = set(profile["claims"]) | confirmed
    known.update(skill_id(label) for identifier, label in profile.get("customSkills", {}).items() if identifier in known)
    experience = job.get("experience") or {}
    required = experience.get("minMonths")
    months = profile.get("experienceMonths")
    matched = sum(identifier in known for identifier in skills)
    eligible = len(skills) + int(required is not None and required > 0)
    if required and months is not None and months >= required:
        matched += 1
    percent = 100 * matched / eligible if eligible and (known or months is not None) else None
    return {
        "percent": percent,
        "skills": [label for identifier, label in skills.items() if identifier in known],
        "confirmed": [label for identifier, label in skills.items() if identifier in confirmed],
        "missing": [label for identifier, label in skills.items() if identifier not in known],
    }


def parse_search(message: str, profile: dict, regions: list[str], previous: dict | None = None) -> dict:
    normalized = key(message)
    base = previous or {}
    filters = {
        "roleId": knowledge_market.role_for(normalized, base.get("roleId") or profile["roleId"]),
        "region": base.get("region", profile["region"]),
        "format": base.get("format", profile["format"]),
        "level": base.get("level"),
        "salaryMin": base.get("salaryMin"),
        "noExperience": base.get("noExperience", False),
    }
    for level in reversed(catalog.LEVELS):
        if any(knowledge_market._contains(normalized, name) for name in knowledge_market.LEVEL_NAMES[level.casefold()]):
            filters["level"] = level
            break
    words = set(query_terms(message))
    for region in sorted(regions[1:], key=len, reverse=True):
        region_words = set(query_terms(region))
        if region_words and region_words <= words:
            filters["region"] = region
            break
    if re.search(r"\b(?:по\s+россии|любой\s+регион|вся\s+россия)\b", normalized):
        filters["region"] = catalog.REGIONS[0]
    formats = {"удален": "Удалённо", "гибрид": "Гибрид", "офис": "Офис"}
    for stem, value in formats.items():
        if re.search(rf"\b{stem}\w*", normalized) and value in catalog.FORMATS:
            filters["format"] = value
            break
    if re.search(r"\bлюбой\s+формат\b", normalized):
        filters["format"] = catalog.FORMATS[0]
    if re.search(r"\b(?:любой\s+грейд|все\s+грейды)\b", normalized):
        filters["level"] = None
    if re.search(r"\b(?:любая\s+зарплата|без\s+фильтра\s+по\s+зарплате)\b", normalized):
        filters["salaryMin"] = None
    if re.search(r"\b(?:без\s+опыта|опыт\s+не\s+требуется)\b", normalized):
        filters["noExperience"] = True
    elif re.search(r"\b(?:любой\s+опыт|без\s+фильтра\s+по\s+опыту)\b", normalized):
        filters["noExperience"] = False
    if pay := re.search(r"\b(?:от|минимум)\s+(\d{1,3}(?:\s\d{3})+|\d+)\s*(тыс\w*|[kк]\b|руб\w*|₽)", normalized):
        number = int(pay[1].replace(" ", ""))
        filters["salaryMin"] = number * (1000 if pay[2].startswith(("т", "k", "к")) else 1)
    return filters


def cohort(jobs: list[dict], role_id: str | None, region: str, work_format: str) -> list[dict]:
    return [
        job for job in jobs
        if job["roleId"] == role_id
        and (region == catalog.REGIONS[0] or region in job.get("regions", [job["region"]]))
        and (work_format == catalog.FORMATS[0] or job["format"] == work_format)
    ]


def salary_offers(jobs: list[dict]) -> list[dict]:
    result = []
    for job in jobs:
        salary = job.get("salary") or {}
        if salary.get("currency") != "RUB" or not (salary.get("min") or salary.get("max")):
            continue
        result.append({"title": job["title"], "url": job["url"], **salary})
    return result


def salary_offer_label(offer: dict) -> str:
    low, high = offer.get("min"), offer.get("max")
    if low and high and low != high:
        amount = f"{low:,}–{high:,} ₽"
    elif low and high:
        amount = f"{low:,} ₽"
    elif low:
        amount = f"от {low:,} ₽"
    else:
        amount = f"до {high:,} ₽"
    return amount.replace(",", " ")


def statistics(session: dict, jobs: list[dict]) -> dict:
    profile = session["profile"]
    role = catalog.get_role(profile["roleId"])
    matching = cohort(jobs, profile["roleId"], profile["region"], profile["format"])
    confirmed = model.confirmed_topics(model.get_evidence(session, profile["roleId"]))
    grouped = {level: [] for level in catalog.LEVELS}
    counts: Counter[str] = Counter()
    labels = {}
    for job in matching:
        skills = vacancy_skills(job)
        counts.update(skills.keys())
        labels.update(skills)
        level, basis = job_level(job)
        if level:
            grouped[level].append((job, fit(job, skills, profile, confirmed)["percent"], basis))
    levels = []
    for level, rows in grouped.items():
        scores = [score for _, score, _ in rows if score is not None]
        grade_jobs = [job for job, _, _ in rows]
        levels.append({
            "level": level, "count": len(rows), "scored": len(scores),
            "inferred": sum(basis == "experience" for _, _, basis in rows),
            "averageMatch": model.round_half_up(mean(scores)) if scores else None,
            "salary": model.published_salary(grade_jobs),
            "salaryOffers": salary_offers(grade_jobs),
        })
    return {
        "roleId": profile["roleId"], "roleName": role["name"] if role else None,
        "region": profile["region"], "format": profile["format"], "total": len(matching), "levels": levels,
        "salaryOffers": salary_offers(matching),
        "skills": [
            {"name": labels[identifier], "count": count, "percent": round(100 * count / len(matching), 1)}
            for identifier, count in sorted(counts.items(), key=lambda item: (-item[1], key(labels[item[0]]), item[0]))
        ],
    }


def market_answer(session: dict, jobs: list[dict], filters: dict) -> dict:
    settings = {name: filters[name] for name in ("roleId", "region", "format")}
    result = statistics({**session, "profile": {**session["profile"], **settings}}, jobs)
    if not result["roleName"]:
        return {"answer": "Укажи роль. Например: «Какие зарплаты у Middle QA?»", "answerMode": "data"}
    lines = [f"{result['roleName']} · {result['region']} · {result['format']}"]
    for row in result["levels"]:
        if filters["level"] and filters["level"] != row["level"]:
            continue
        if not filters["level"] and not row["count"]:
            continue
        overlap = f" · среднее совпадение {row['averageMatch']}%" if row["averageMatch"] is not None else ""
        salary = row["salary"]
        pay = (
            f"{salary['min']:,}–{salary['max']:,} ₽ · {salary['count']} вилок".replace(",", " ")
            if salary else ", ".join(salary_offer_label(offer) for offer in row["salaryOffers"][:3])
            or "работодатели не указали суммы"
        )
        lines.append(f"{row['level']} · {row['count']} вакансий{overlap} · {pay}")
    if len(lines) == 1:
        lines.append(f"В выборке {result['total']} вакансий без указанного грейда." if result["total"] else
                     "В актуальном снимке нет вакансий по этим условиям.")
    if not filters["level"] and result["salaryOffers"]:
        lines.append(f"Суммы опубликованы в {len(result['salaryOffers'])} объявлениях по роли.")
    return {"answer": "\n".join(lines) + "\n\nПодробности доступны в разделе «Статистика» для условий профиля.", "answerMode": "data"}


def vacancies(
    session: dict, jobs: list[dict], filters: dict, evidence: dict[str, float], required_skill: str | None = None,
) -> dict:
    role_id = filters["roleId"]
    role = catalog.get_role(role_id)
    if not role:
        return {"answer": "Укажи роль в запросе или в профиле. Например: «Найди вакансии Junior QA».", "vacancies": []}
    matching = cohort(jobs, role_id, filters["region"], filters["format"])
    confirmed = model.confirmed_topics(model.get_evidence(session, role_id))
    ranked = []
    for job in matching:
        level, basis = job_level(job)
        if filters["level"] and filters["level"] != level:
            continue
        if filters["noExperience"] and (job.get("experience") or {}).get("minMonths") != 0:
            continue
        salary = job.get("salary") or {}
        if filters["salaryMin"] and (salary.get("currency") != "RUB" or (salary.get("min") or 0) < filters["salaryMin"]):
            continue
        skills = vacancy_skills(job)
        if required_skill and required_skill not in skills:
            continue
        details = fit(job, skills, session["profile"], confirmed)
        ranked.append((job, details, level, basis))
    ranked.sort(key=lambda item: (
        -(item[1]["percent"] if item[1]["percent"] is not None else -1),
        -evidence.get(f"DV-{item[0]['id']}", 0), item[0]["id"],
    ))
    cards = []
    sources = []
    offset = filters.get("offset", 0)
    for job, details, level, basis in ranked[offset:offset + 8]:
        cards.append({
            **{name: job.get(name) for name in ("id", "title", "company", "region", "regions", "format", "salary", "url")},
            "experience": {name: (job.get("experience") or {}).get(name) for name in ("minMonths", "maxMonths")},
            "level": level, "levelBasis": basis,
            "matchPercent": model.round_half_up(details["percent"]) if details["percent"] is not None else None,
            **{name: details[name] for name in ("skills", "confirmed", "missing")},
        })
        sources.append({"id": f"DV-{job['id']}", "title": job["title"], "url": job["url"], "version": job.get("snapshotVersion")})
    scope = " · ".join(filter(None, (role["name"], filters["level"], filters["region"], filters["format"])))
    if not cards:
        if offset and ranked:
            return {"answer": f"Показаны все {len(ranked)} вакансий по условиям «{scope}».", "vacancies": []}
        return {"answer": f"Для условий «{scope}» в актуальном снимке нет вакансий. Можно указать другой регион, грейд или формат.", "vacancies": []}
    selection = f"Показываю {offset + 1}–{offset + len(cards)}." if offset else f"Показываю {len(cards)} с наибольшим совпадением."
    return {
        "answer": f"{scope}. Нашёл вакансий — {len(ranked)}. {selection}",
        "answerMode": "data", "vacancies": cards, "sources": sources, "total": len(ranked),
    }
