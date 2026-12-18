"""Доменные правила SalarySense.

Здесь реализованы правила, которые в демо-версии описаны в
``app/frontend/demo/model.mjs``: совпадение с вакансией (matching-v0.1),
зарплатная статистика (salary-v0.1), профиль, попытки и письмо. Числовые
решения принимает код; языковая модель к этим числам не допускается.

Правила перенесены без изменения поведения: те же входы дают те же числа,
что и в демо-API, включая округление половины вверх (``Math.round``).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any

from . import catalog
from .market_skills import display_label, observed_labels
from .market_skills import skill_id as listed_skill_id

# Москва живёт в UTC+3 круглый год, отдельная база часовых поясов не нужна.
MOSCOW = timezone(timedelta(hours=3))
SCORES = (0.25, 0.5, 0.75, 1.0)
KNOWN_RANK = len(SCORES) - 1
DEFAULT_FILTERS = {"region": catalog.REGIONS[0], "format": catalog.FORMATS[0]}


def portal_date() -> str:
    """Дата в часовом поясе портала, формат ``ГГГГ-ММ-ДД``."""
    return datetime.now(MOSCOW).date().isoformat()


def round_half_up(value: float) -> int:
    """Округляет половину вверх, как ``Math.round`` в демо-API."""
    return math.floor(value + 0.5)


def initial_materials() -> list[dict[str, Any]]:
    """Копия исходного банка критериев и вопросов для новой сессии."""
    return copy.deepcopy([*catalog.MATERIALS, *catalog.LEARNING_CHECKS])


def add_learning_checks(session: dict[str, Any]) -> None:
    """Add new seed banks to existing sessions without reviving retired material."""
    existing = {item["id"] for item in session["materials"]}
    session["materials"].extend(
        copy.deepcopy(item) for item in catalog.LEARNING_CHECKS if item["id"] not in existing
    )


_DEMO_MATERIAL_IDS = {item["id"] for item in catalog.MATERIALS}
_SAMPLE_CLAIMS = {"html-css": 2, "javascript": 3, "typescript": 2, "react": 2, "api": 1, "git": 2}


def remove_demo_data(session: dict[str, Any]) -> None:
    profile = session["profile"]
    if profile.get("sample"):
        if profile["revision"] == 1:
            profile["roleId"] = None
        profile["claims"] = {
            skill: rank for skill, rank in profile["claims"].items()
            if skill not in _SAMPLE_CLAIMS or _SAMPLE_CLAIMS[skill] != rank
        }
        profile["sample"] = False
        profile["revision"] += 1
    session["materials"] = [
        item for item in session["materials"] if item["id"] not in _DEMO_MATERIAL_IDS
    ]
    session["attempts"] = [
        item for item in session["attempts"] if item["checkId"] not in _DEMO_MATERIAL_IDS
    ]


def normalize_binary_claims(session: dict[str, Any]) -> None:
    """Previous positive experience ranks become a single knowledge claim."""
    claims = session["profile"]["claims"]
    for skill_id in claims:
        claims[skill_id] = KNOWN_RANK
    initialize_resume_fields(session["profile"])


def initialize_resume_fields(profile: dict[str, Any]) -> None:
    for key, default in (
        ("resume", None), ("customSkills", {}),
        ("experienceMonths", None), ("experienceText", ""),
    ):
        profile.setdefault(key, default)


def new_session(sample: bool, *, demo_fixtures: bool = True) -> dict[str, Any]:
    """Новая сессия. Первому посетителю демо достаётся учебный профиль."""
    attempts: list[dict[str, Any]] = []
    if sample:
        for index, check in enumerate(catalog.CHECKS[:2]):
            attempts.append(
                {
                    "id": f"sample-{check['id']}",
                    "checkId": check["id"],
                    "revision": 1,
                    "roleId": check["roleId"],
                    "answers": {},
                    "result": {
                        "date": catalog.SNAPSHOT["date"],
                        "correct": 3 if index == 0 else 2,
                        "total": len(check["questions"]),
                        "areas": [
                            {
                                "name": question["area"],
                                "status": "unknown" if index == 1 and position == 2 else "correct",
                            }
                            for position, question in enumerate(check["questions"])
                        ],
                    },
                }
            )
    profile = {
        "roleId": "frontend" if sample else None,
        **DEFAULT_FILTERS,
        "revision": 1,
        "sample": sample,
        "claims": dict(_SAMPLE_CLAIMS) if sample else {},
    }
    if not demo_fixtures:
        initialize_resume_fields(profile)
    return {
        "profile": profile,
        "materials": initial_materials() if demo_fixtures else copy.deepcopy(catalog.LEARNING_CHECKS),
        "attempts": attempts,
    }


def check_card(material: dict[str, Any]) -> dict[str, Any]:
    """Публичная карточка проверки без ключей ответов."""
    return {
        "id": material["id"],
        "roleId": material["roleId"],
        "skillId": material["skillId"],
        "topic": material["checkTopic"],
        "title": material["title"],
        "scope": material["topic"],
        "limit": material["limit"],
        "version": f"{material['bankVersion']}-v{material['version']}",
        "source": material["source"],
        "minutes": material["minutes"],
        "count": len(material["questions"]),
    }


def published_checks(session: dict[str, Any]) -> list[dict[str, Any]]:
    """Опубликованные версии банков вопросов текущей сессии."""
    return [
        check_card(item)
        for item in session["materials"]
        if item["type"] == "quiz" and item["status"] == "published"
    ]


def attempt_material(session: dict[str, Any], attempt: dict[str, Any]) -> dict[str, Any] | None:
    """Версия банка, закреплённая за попыткой."""
    for item in session["materials"]:
        if (
            item["type"] == "quiz"
            and item["id"] == attempt["checkId"]
            and item["version"] == attempt["revision"]
        ):
            return item
    return None


def public_attempt(session: dict[str, Any], attempt: dict[str, Any]) -> dict[str, Any]:
    """Попытка глазами пользователя: варианты без ключа и сохранённые ответы."""
    material = attempt_material(session, attempt)
    if material is None:
        # Банк вопросов удалён из сессии — попытка остаётся, но без вопросов.
        raise LookupError(f"Материал попытки {attempt['checkId']} не найден")
    return {
        **check_card(material),
        "id": attempt["id"],
        "checkId": material["id"],
        "answers": attempt["answers"],
        "result": attempt["result"],
        "checkState": "complete" if attempt["result"] else "active",
        "returnTo": attempt.get("returnTo"),
        **(
            {"generated": True, "sources": material["sources"]}
            if material["status"] == "private" else {}
        ),
        "questions": [
            {"id": index, "text": question["text"], "options": [*question["options"], "Не знаю"]}
            for index, question in enumerate(material["questions"])
        ],
    }


def get_evidence(session: dict[str, Any], role_id: str | None) -> list[dict[str, Any]]:
    """Завершённые проверки роли как доказательства."""
    evidence = []
    for attempt in session["attempts"]:
        if attempt["roleId"] != role_id or not attempt["result"]:
            continue
        card = public_attempt(session, attempt)
        evidence.append(
            {
                "id": card["id"],
                "checkId": card["checkId"],
                "skillId": card["skillId"],
                "topic": card["topic"],
                "scope": card["scope"],
                "title": card["title"],
                "date": card["result"]["date"],
                "source": card["source"],
                "version": card["version"],
                "correct": card["result"]["correct"],
                "total": card["result"]["total"],
            }
        )
    return evidence


def find_matches(
    requirements: Iterable[dict[str, Any]],
    claims: dict[str, int],
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    """Покрытие требований: ``profile`` по заявленному и проверенному, ``verified`` только по проверкам."""
    rows = []
    for item in requirements:
        declared = SCORES[claims[item["id"]]] if item["id"] in claims else 0.0
        checked = [
            record
            for record in evidence
            if record["skillId"] == item["id"] and record["topic"] == item["topic"]
        ]
        verified = max(
            [0.0] + [record["correct"] / record["total"] for record in checked if record["total"]]
        )
        rows.append(
            {
                **item,
                "declared": declared,
                "checked": checked,
                "verified": verified,
                "profileShare": min(1.0, max(declared, verified) / item["expected"]),
                "checkedShare": min(1.0, verified / item["expected"]),
            }
        )

    total = sum(row["weight"] for row in rows)
    has_evidence = any(row["declared"] or row["checked"] for row in rows)

    def percent(key: str) -> int | None:
        if not total or not has_evidence:
            return None
        return round_half_up(100 * sum(row[key] * row["weight"] for row in rows) / total)

    return {
        "profile": percent("profileShare"),
        "verified": percent("checkedShare"),
        "gaps": [row["skill"] for row in rows if has_skill_gap(row)],
        "unknown": [row["skill"] for row in rows if not row["declared"] and not row["checked"]],
        "rows": rows,
        "version": "matching-demo-v0.1",
    }


def has_skill_gap(row: dict[str, Any]) -> bool:
    return (
        row["mandatory"]
        and bool(row["declared"] or row["checked"])
        and row["profileShare"] < 1
    )


def salary_stats(offers: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Медиана середины двусторонних вилок и причины исключений (salary-v0.1)."""
    offers = list(offers)
    values: list[float] = []
    counts = {"salary": 0, "missing": 0, "oneSided": 0, "incompatible": 0}
    for offer in offers:
        salary = offer.get("salary")
        if not salary or (not salary.get("min") and not salary.get("max")):
            counts["missing"] += 1
            continue
        counts["salary"] += 1
        if (
            salary.get("currency") != "RUB"
            or salary.get("tax") != "gross"
            or salary.get("period") != "month"
        ):
            counts["incompatible"] += 1
            continue
        if not salary.get("min") or not salary.get("max"):
            counts["oneSided"] += 1
            continue
        values.append((salary["min"] + salary["max"]) / 2)
    values.sort()

    def quantile(share: float) -> int:
        index = (len(values) - 1) * share
        lower = math.floor(index)
        upper = math.ceil(index)
        return round_half_up(values[lower] + (values[upper] - values[lower]) * (index - lower))

    enough = len(values) >= 10
    bins = [
        {"max": 150_000, "label": "до 150"},
        {"max": 180_000, "label": "150–179"},
        {"max": 210_000, "label": "180–209"},
        {"max": 240_000, "label": "210–239"},
        {"max": 270_000, "label": "240–269"},
        {"max": 300_000, "label": "270–299"},
        {"max": math.inf, "label": "300+"},
    ]
    histogram = [
        {
            "label": item["label"],
            "count": sum(
                1
                for value in values
                if value < item["max"] and (position == 0 or value >= bins[position - 1]["max"])
            ),
        }
        for position, item in enumerate(bins)
    ]
    return {
        **counts,
        "total": len(offers),
        "eligible": len(values),
        "minimum": 10,
        "version": "salary-demo-v0.1",
        "median": quantile(0.5) if enough else None,
        "lower": quantile(0.25) if enough else None,
        "upper": quantile(0.75) if enough else None,
        "histogram": histogram if enough else [],
        "currency": "RUB",
        "tax": "gross",
        "period": "month",
    }


def _fits(setting: str, value: str, options: list[str]) -> bool:
    return setting == options[0] or setting == value


def published_salary(offers: Iterable[dict[str, Any]]) -> dict | None:
    """Describe published RUB ranges within the same recorded payment terms."""
    groups: dict[tuple, list[tuple[int, int]]] = {}
    for offer in offers:
        salary = offer.get("salary")
        if not salary or salary["currency"] != "RUB":
            continue
        low, high = salary["min"], salary["max"]
        if low and high and low <= high:
            groups.setdefault((salary["period"], salary["tax"]), []).append((low, high))
    if not groups:
        return None
    (period, tax), ranges = max(groups.items(), key=lambda item: (
        len(item[1]), item[0][0] is not None, item[0][1] is not None,
        str(item[0]),
    ))
    return {
        "count": len(ranges), "period": period, "tax": tax, "currency": "RUB",
        "median": round_half_up(median((low + high) / 2 for low, high in ranges)),
        "min": min(low for low, _ in ranges),
        "max": max(high for _, high in ranges),
    }


def listed_skill_overlap(session: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    if not observed_labels(job):
        return {}
    profile = session["profile"]
    claims = profile["claims"] if profile["roleId"] == job["roleId"] else {}
    matches = {}
    for label in observed_labels(job):
        identifier = listed_skill_id(label)
        if identifier in claims:
            matches.setdefault(identifier, display_label(label))
    return {"matchedListedSkills": list(matches.values())}


def confirmed_topics(evidence: list[dict]) -> set[str]:
    return {
        item["skillId"] for item in evidence
        if item["total"] and item["correct"] == item["total"]
    }


def live_skill_coverage(profile: dict, job: dict, confirmed: set[str]) -> dict | None:
    if profile["roleId"] != job["roleId"]:
        return None
    skills = {}
    for label in observed_labels(job):
        identifier = listed_skill_id(label)
        skills.setdefault(identifier, catalog.SKILLS.get(identifier, {}).get("name", display_label(label)))
    skills.update({requirement["id"]: requirement["skill"] for requirement in job["requirements"]})
    if not skills:
        return None
    total = len(skills)
    groups: dict[str, list[str]] = {"confirmed": [], "known": [], "unknown": []}
    for identifier, label in sorted(skills.items(), key=lambda item: item[1].casefold()):
        if identifier in confirmed:
            group = "confirmed"
        elif identifier in profile["claims"]:
            group = "known"
        else:
            group = "unknown"
        groups[group].append(label)
    verified = len(groups["confirmed"])
    covered = len(groups["known"]) + verified
    return {
        **groups, "total": total,
        "profile": round_half_up(100 * covered / total),
        "verified": round_half_up(100 * verified / total),
        "version": "live-skill-coverage-v1",
    }


def market(
    session: dict[str, Any],
    role_id: str | None,
    filters: dict[str, str],
    mode: str,
    *,
    live_source: dict[str, Any] | None = None,
    live_jobs: Iterable[dict[str, Any]] = (),
) -> dict[str, Any]:
    """Сводка рынка по выбранным условиям. Demo и live не смешиваются."""
    source_unavailable = mode == "live" and live_source is None
    source = catalog.SNAPSHOT if mode == "demo" else live_source
    candidates = catalog.VACANCIES if mode == "demo" else live_jobs
    offers = (
        [
            job
            for job in candidates
            if job["roleId"] == role_id
            and _fits(filters["region"], job["region"], catalog.REGIONS)
            and _fits(filters["format"], job["format"], catalog.FORMATS)
        ]
        if catalog.get_role(role_id) is not None
        else []
    )
    active = [job for job in offers if job["status"] == "active"]
    frequency: dict[str, dict[str, Any]] = {}
    for job in active:
        seen = set()
        for requirement in job["requirements"]:
            seen.add(requirement["id"])
            item = frequency.setdefault(
                requirement["id"],
                {"id": requirement["id"], "skill": requirement["skill"], "count": 0},
            )
            item["count"] += 1
        for label in observed_labels(job):
            identifier = listed_skill_id(label)
            if identifier in seen:
                continue
            seen.add(identifier)
            item = frequency.setdefault(identifier, {
                "id": identifier,
                "skill": catalog.SKILLS.get(identifier, {}).get("name", display_label(label)),
                "count": 0,
            })
            item["count"] += 1
    evidence = get_evidence(session, role_id)
    confirmed = confirmed_topics(evidence)
    jobs = []
    for job in offers:
        summary = {key: value for key, value in job.items() if key not in {"requirements", "description"}}
        coverage = live_skill_coverage(session["profile"], job, confirmed) if mode == "live" else None
        jobs.append(
            {
                **summary,
                **listed_skill_overlap(session, job),
                **job_match(session, job["requirements"], role_id, evidence, detailed=False),
                **({"skillCoverage": {key: coverage[key] for key in ("profile", "verified")}} if coverage else {}),
            }
        )
    salary = salary_stats(active)
    if mode == "live" and live_source:
        salary["version"] = "salary-v0.1"
        salary["published"] = published_salary(active)
    return {
        "source": source,
        "roleId": role_id,
        "filters": filters,
        "status": "source-unavailable" if source_unavailable else ("ready" if active else "empty"),
        "active": len(active),
        "stale": sum(1 for job in offers if job["status"] == "stale"),
        "archived": sum(1 for job in offers if job["status"] == "archived"),
        "salary": salary,
        "requirements": sorted(frequency.values(), key=lambda item: item["count"], reverse=True),
        "jobs": jobs,
    }


def job_match(
    session: dict[str, Any],
    requirements: list[dict[str, Any]],
    role_id: str,
    evidence: list[dict[str, Any]] | None = None,
    detailed: bool = True,
) -> dict[str, Any]:
    """Сравнение требований вакансии с профилем только совпадающей роли."""
    profile = session["profile"]
    if evidence is None:
        evidence = get_evidence(session, role_id)
    same_role = profile["roleId"] == role_id
    result = find_matches(
        requirements,
        profile["claims"] if same_role else {},
        evidence if same_role else [],
    )
    rows = result.pop("rows")
    match = {**result, "rows": rows} if detailed else result
    return {"match": match, "profileRevision": profile["revision"]}


def explanation(job: dict[str, Any], comparison: dict[str, Any]) -> dict[str, Any]:
    """Детерминированный разбор без модели: числа, обязательный пробел, доказательство."""
    match = comparison["match"]
    profile_revision = comparison["profileRevision"]
    if job["id"] == "frontend-3" or job["status"] != "active":
        return {"state": "unavailable"}
    if match["profile"] is None:
        return {"state": "insufficient-context"}
    unique: list[dict[str, Any]] = []
    for row in [
        next((item for item in match["rows"] if item["verified"] > 0), None),
        next(
            (item for item in match["rows"] if has_skill_gap(item)), None
        ),
    ]:
        if row is not None and all(existing["id"] != row["id"] for existing in unique):
            unique.append(row)
    sources: dict[str, dict[str, Any]] = {}
    sections: list[dict[str, Any]] = []
    for row in unique:
        requirement_id = f"vacancy:{job['id']}:{row['id']}"
        sources[requirement_id] = {
            "id": requirement_id,
            "title": f"Требование вакансии · {row['skill']}",
            "version": job["snapshotVersion"],
            "fragment": row["text"],
        }
        evidence = next((item for item in row["checked"] if item["correct"] > 0), None)
        if evidence is None and row["checked"] and not row["declared"]:
            evidence = row["checked"][0]
        if evidence:
            sources[evidence["id"]] = {
                "id": evidence["id"],
                "title": f"Результат короткой проверки · {evidence['scope']}",
                "version": evidence["version"],
                "fragment": (
                    f"{evidence['correct']} из {evidence['total']} верных ответов. "
                    f"Источник: {evidence['source']}."
                ),
            }
            sections.append(
                {
                    "text": (
                        f"Часть требования по {row['skill']} покрыта проверкой "
                        f"по теме «{evidence['scope']}»."
                        if evidence["correct"]
                        else f"В проверке по теме «{evidence['scope']}» нет верных ответов."
                    ),
                    "citationIds": [requirement_id, evidence["id"]],
                }
            )
        elif row["declared"]:
            profile_id = f"profile:{profile_revision}:{row['id']}"
            sources[profile_id] = {
                "id": profile_id,
                "title": "Заявленный опыт",
                "version": f"Профиль v{profile_revision}",
                "fragment": f"Отметка пользователя по навыку «{row['skill']}».",
            }
            sections.append(
                {
                    "text": (
                        f"Опыт по {row['skill']} отмечен в профиле. "
                        "Обязательное требование покрыто частично."
                    ),
                    "citationIds": [requirement_id, profile_id],
                }
            )
    if not sections:
        return {"state": "insufficient-context"}
    return {
        "state": "ready",
        "mode": "demo",
        "sections": sections,
        "sources": list(sources.values()),
    }


def public_profile(session: dict[str, Any]) -> dict[str, Any]:
    """Профиль с доказательствами и попытками текущей роли."""
    profile = session["profile"]
    attempts = []
    for attempt in session["attempts"]:
        if attempt["roleId"] != profile["roleId"]:
            continue
        material = attempt_material(session, attempt)
        attempts.append(
            {
                "id": attempt["id"],
                "checkId": attempt["checkId"],
                "skillId": material["skillId"] if material else None,
                "complete": bool(attempt["result"]),
                "title": material["title"] if material else None,
                "scope": material["topic"] if material else None,
                **({"generated": True} if material and material["status"] == "private" else {}),
            }
        )
    return {
        **{key: value for key, value in profile.items() if not key.startswith("_")},
        "evidence": get_evidence(session, profile["roleId"]),
        "attempts": attempts,
    }


def make_letter(
    job: dict[str, Any], session: dict[str, Any], facts: list[str],
    roles: dict[str, dict] | None = None, skills: dict[str, dict] | None = None,
    *, binary_claims: bool = False,
) -> str:
    """Черновик письма только из выбранных фактов профиля."""
    role = roles.get(job["roleId"]) if roles is not None else catalog.get_role(job["roleId"])
    if role is None:
        raise LookupError(f"Роль {job['roleId']} отсутствует в каталоге")
    evidence = get_evidence(session, role["id"])
    profile = session["profile"]
    allowed: list[tuple[str, str]] = []
    skills = catalog.SKILLS if skills is None else skills
    for skill_id in role["skillIds"]:
        rank = profile["claims"].get(skill_id)
        if isinstance(rank, int) and not isinstance(rank, bool):
            name = skills[skill_id]["name"]
            statement = (
                f"Я знаком(а) с «{name}»."
                if binary_claims
                else f"Мой заявленный опыт с «{name}» — {catalog.EXPERIENCE[rank].lower()}."
            )
            allowed.append(
                (
                    f"claim:{skill_id}",
                    statement,
                )
            )
    for item in evidence:
        if item["correct"] > 0:
            allowed.append(
                (
                    f"evidence:{item['id']}",
                    f"В короткой проверке по теме «{item['scope']}» я дал(а) {item['correct']} из {item['total']} правильных ответов.",
                )
            )
    paragraphs = (
        [text for fact_id, text in allowed if fact_id in facts]
        if profile["roleId"] == job["roleId"]
        else []
    )
    return "\n\n".join(
        [
            f"Здравствуйте! Меня заинтересовала позиция «{job['title']}» в {job['company']}.",
            *paragraphs,
            "Буду рад(а) обсудить задачи команды и ответить на вопросы.",
        ]
    )
