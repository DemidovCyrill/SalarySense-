"""Answer grounded questions about role rubrics and the local vacancy bank."""

from __future__ import annotations

import re

from . import catalog, level_criteria, model
from .market_skills import ALIASES, key, observed_labels

LEVEL_NAMES = {
    "intern": ("intern", "стажер", "стажировка"),
    "junior": ("junior", "джун", "джуниор", "начинающий", "младший"),
    "middle": ("middle", "mid", "мидл", "миддл", "мидла"),
    "senior": ("senior", "сеньор", "сениор", "сеньора", "старший"),
    "lead": ("lead", "лид", "лида"),
}
ROLE_NAMES = {
    "frontend": ("фронтенд", "front-end"),
    "backend": ("бэкенд", "бекенд", "back-end"),
    "qa": ("тестировщик", "тестировщика", "qa"),
    "devops": ("девопс",),
    "designer": ("дизайнер", "дизайнера"),
    "security": ("иб", "кибербезопасность"),
    "analyst": ("аналитик", "аналитика"),
}


def _contains(text: str, value: str) -> bool:
    return bool(value) and re.search(rf"(?<!\w){re.escape(key(value))}(?!\w)", text) is not None


def role_for(question: str, selected: str | None = None) -> str | None:
    matches = {}
    for role in catalog.ROLES:
        names = [
            role["id"],
            role["name"],
            *role.get("aliases", []),
            *ROLE_NAMES.get(role["id"], ()),
        ]
        matches.update({len(name): role["id"] for name in names if _contains(question, name)})
    return matches[max(matches)] if matches else selected


def skill_for(question: str, skills: dict[str, dict]) -> str | None:
    skill_text = re.split(r"\b(?:навык[аиуе]?|знани[ея])\b", question, maxsplit=1)[-1]
    candidates = [
        (len(name), identifier)
        for identifier, skill in skills.items()
        for name in (identifier, skill["name"], *skill.get("aliases", []))
        if _contains(skill_text, name)
    ]
    candidates.extend(
        (len(name), identifier)
        for name, identifier in ALIASES.items()
        if identifier in skills and _contains(skill_text, name)
    )
    return max(candidates)[1] if candidates else None


def intent(question: str) -> str | None:
    if _contains(question, "esco"):
        return "esco"
    if re.search(
        r"\b(?:состав\w*|сгенериру\w*|придум\w*|подготов\w*|созда\w*|дай)\b", question
    ) and re.search(r"\b(?:вопрос\w*|тест\w*|квиз\w*)\b", question):
        return "quiz"
    if re.search(r"\bвопрос\w*\b", question) and re.search(
        r"\b(?:покажи\w*|примеры?|в\s+базе|для\s+самопроверки)\b", question
    ):
        return "practice"
    if re.search(r"\b(?:где|как\s+часто|в\s+каких\s+ролях)\s+встреча\w*\b", question):
        return "skill"
    if re.search(r"\b(?:какие|каких|какой)\s+(?:\w+\s+){0,2}навык\w*\b", question) and re.search(
        r"\b(?:изуч\w*|освои\w*|подтян\w*|прокач\w*|учить)\b", question
    ):
        return "learning"
    if re.search(r"\bваканси\w*\b", question):
        personal = re.search(
            r"\b(?:(?:под|для)\s+меня|мне\s+под(?:ход|ой)\w*|(?:под|по)\s+мо(?:й|ей|ему|им|ю|его|ем|их))\b",
            question,
        )
        if personal or re.fullmatch(r"(?:подбери|порекомендуй)(?:\s+мне)?\s+ваканси(?:и|ю)[.!?]?", question):
            return "vacancies"
        if re.search(
            r"\b(?:найди\w*|покажи\w*|подбери\w*|порекомендуй\w*|каки[ея]\s+ваканси\w*|в\s+вакансии)\b",
            question,
        ):
            return "vacancy_search"
    if re.search(r"\bнавык\w*\b", question) and re.search(
        r"\b(?:нуж\w*|требу\w*|востребован\w*)\b", question
    ):
        return "skills"
    return None


def answer(text: str, sources: list[dict] | None = None, **extra) -> dict:
    return {"answer": text, "sources": sources or [], **extra}


def role_skills(
    question: str, session: dict, jobs: list[dict], source: dict | None, *, learning: bool = False
) -> dict:
    profile = session["profile"]
    role = catalog.get_role(role_for(question, profile["roleId"]))
    if role is None:
        return answer("Укажи роль. Например: «Какие навыки нужны на Middle Backend?»")
    level = next(
        (
            item
            for item in catalog.LEVELS
            if any(_contains(question, name) for name in LEVEL_NAMES[item.casefold()])
        ),
        None,
    )
    rubric = next(
        item
        for item in level_criteria.for_role(session, role)
        if item["level"] == (level or "Middle")
    )
    subjects = rubric["content"][0]["text"]
    scope = f"{level} · {role['name']}" if level else role["name"]
    basics = (
        subjects.partition(": ")[2]
        if level
        else ", ".join(map(catalog.skill_name, role["skillIds"])) + "."
    )
    response = [scope] if learning else [f"{scope}\n\nБазовые навыки: {basics}"]
    citations = [
        {
            "id": rubric["id"],
            "title": f"Ориентир для роли {role['name']}",
            "fragment": subjects if level else basics,
            "version": rubric["version"],
        }
    ]
    active = [job for job in jobs if job["roleId"] == role["id"]]
    exact = [job for job in active if job["level"] == level] if level else active
    cohort = exact or active
    summary = model.market(
        session,
        role["id"],
        {"region": catalog.REGIONS[0], "format": catalog.FORMATS[0]},
        "live",
        live_source=source,
        live_jobs=cohort,
    )
    known = set()
    if learning and role["id"] == profile["roleId"]:
        known = set(profile["claims"]) | model.confirmed_topics(model.get_evidence(session, role["id"]))
    frequencies = [item for item in summary["requirements"] if item["id"] not in known][:8]
    if frequencies:
        count = len(cohort)
        rows = "\n".join(f"• {item['skill']} — {item['count']} из {count}" for item in frequencies)
        sample = "Все грейды по роли" if not exact and level else "Срез вакансий"
        if learning:
            response.append("Что изучить в первую очередь · по частоте в вакансиях:")
        response.append(f"{sample}, {count} объявлений:\n{rows}")
        if not exact and level:
            response.append(f"В снимке нет вакансий с явным уровнем {level}.")
        citations.append(
            {
                "id": "market-sample",
                "title": "Частота навыков в вакансиях",
                "fragment": rows,
                "version": source["version"],
            }
        )
        for job in [job for job in cohort if observed_labels(job) and job.get("url")][:2]:
            citations.append(
                {
                    "id": job["id"],
                    "title": job["title"],
                    "fragment": ", ".join(dict.fromkeys(observed_labels(job))),
                    "version": job["snapshotVersion"],
                    "doc": job["source"],
                    "url": job["url"],
                }
            )
    else:
        if learning and summary["requirements"]:
            response.append("Все навыки из этой выборки уже отмечены в профиле или подтверждены тестом.")
        else:
            response.append("В актуальном снимке пока мало данных о навыках по этой роли.")
            if learning:
                catalog_topics = [catalog.skill_name(skill_id) for skill_id in role["skillIds"] if skill_id not in known]
                if catalog_topics:
                    response.append("Темы из каталога для изучения: " + ", ".join(catalog_topics) + ".")
    return answer("\n\n".join(response), citations)


def recommendations(session: dict, jobs: list[dict]) -> dict:
    profile = session["profile"]
    role_id = profile["roleId"]
    if role_id is None:
        return answer("Выбери роль в профиле, чтобы подобрать вакансии.")
    confirmed = model.confirmed_topics(model.get_evidence(session, role_id))
    if not confirmed:
        return answer("Пройди хотя бы одну проверку навыка по своей роли, чтобы получить подборку.")
    ranked = []
    for job in jobs:
        if job["roleId"] != role_id:
            continue
        if profile["region"] not in {catalog.REGIONS[0], job["region"]}:
            continue
        if profile["format"] not in {catalog.FORMATS[0], job["format"]}:
            continue
        coverage = model.live_skill_coverage(profile, job, confirmed)
        if coverage and coverage["confirmed"]:
            count = len(coverage["confirmed"])
            ranked.append((count / coverage["total"], count, job, coverage))
    ranked.sort(key=lambda item: (-item[0], -item[1], item[2]["id"]))
    results, sources = [], []
    for _, count, job, coverage in ranked[:5]:
        names = coverage["confirmed"]
        total = coverage["total"]
        results.append(
            {
                "id": job["id"],
                "title": job["title"],
                "company": job["company"],
                "percent": coverage["verified"],
                "confirmed": count,
                "total": total,
                "skills": names,
            }
        )
        sources.append(
            {
                "id": job["id"],
                "title": job["title"],
                "url": job["url"],
                "version": job["snapshotVersion"],
                "doc": job["source"],
                "fragment": f"{count} из {total} навыков: {', '.join(names)}.",
            }
        )
    text = (
        "Подборка по твоей роли и условиям профиля. Процент — доля навыков из объявления, "
        "по которым ты полностью прошёл хотя бы одну тему проверки."
    )
    if not results:
        text = "В актуальных вакансиях по твоей роли и условиям профиля пока нет совпадений с подтверждёнными навыками."
    return answer(text, sources, vacancies=results)
