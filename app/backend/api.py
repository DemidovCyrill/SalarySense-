"""HTTP-контракт SalarySense.

Маршруты повторяют контракт демо-API из ``spec/tech/frontend.md`` и
``app/frontend/demo/server.mjs``: те же пути, поля и коды ошибок. Отличие —
состояние сессий хранится в SQLite, а вопрос к базе знаний обрабатывает
настоящий RAG-конвейер (BM25 + языковая модель), а не подготовленные ответы.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool

from . import assistant_market, catalog, knowledge_market, model, resume
from .errors import ApiError
from .level_criteria import for_role as calculated_criteria
from .rag import quiz
from .rag.answer import RagUnavailable
from .rag.llm import LlmUnavailable
from .vacancy_description import DescriptionUnavailable, SkillMentions, fetch_description
from .vacancy_feed import is_stale, job_is_stale

logger = logging.getLogger(__name__)

router = APIRouter()

_RETURN_TO = re.compile(r"^#/(?:checks|skills|vacancies/[\w-]+)$")


def _settings(request: Request):
    return request.app.state.settings


def _session(request: Request) -> dict[str, Any]:
    return request.state.session_state


def _roles(request: Request) -> dict[str, dict]:
    if _settings(request).demo_fixtures:
        return {role["id"]: role for role in catalog.ROLES}
    return request.app.state.market_skills.roles


def _skills(request: Request) -> dict[str, dict]:
    return catalog.SKILLS if _settings(request).demo_fixtures else request.app.state.market_skills.skills


def _regions(request: Request) -> list[str]:
    if _settings(request).demo_fixtures:
        return catalog.REGIONS
    extra = {
        region for job in request.app.state.live_jobs.values()
        for region in job.get("regions", [job["region"]])
        if region and region not in catalog.REGIONS
    }
    selected = _session(request)["profile"]["region"]
    if selected not in catalog.REGIONS:
        extra.add(selected)
    return [*catalog.REGIONS, *sorted(extra)]


async def read_body(request: Request) -> dict[str, Any]:
    """Читает JSON-объект с ограничением размера и единым сообщением об ошибке."""
    raw = await _bounded_body(request, _settings(request).body_limit, "Данные запроса слишком большие.")
    try:
        payload = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ApiError(400, "Не удалось прочитать запрос.") from None
    if not isinstance(payload, dict):
        raise ApiError(400, "Не удалось прочитать запрос.")
    return payload


async def _bounded_body(request: Request, limit: int, message: str) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isascii() and declared.isdigit() and (
        len(declared) > 12 or int(declared) > limit
    ):
        raise ApiError(413, message)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            raise ApiError(413, message)
        raw.extend(chunk)
    return bytes(raw)


def _public_material(material: dict[str, Any]) -> dict[str, Any]:
    """Версия материала без ключей ответов."""
    result = {key: value for key, value in material.items() if key != "questions"}
    if material.get("questions"):
        result["questions"] = [
            {
                key: item[key] for key in ("text", "area", "options", "sourceId") if key in item
            }
            for item in material["questions"]
        ]
    return result


def _valid_text(value: Any, max_length: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= max_length


def _edit_questions(previous: list[dict[str, Any]], questions: Any) -> list[dict[str, Any]]:
    if not isinstance(questions, list) or len(questions) != len(previous):
        raise ApiError(400, "Число вопросов в версии должно совпадать с исходным банком.")
    updated: list[dict[str, Any]] = []
    for index, item in enumerate(previous):
        question = questions[index] if isinstance(questions[index], dict) else {}
        text, area, options = question.get("text"), question.get("area"), question.get("options")
        if not (_valid_text(text, 800) and _valid_text(area, 160)):
            raise ApiError(400, f"Заполните формулировку и тему вопроса {index + 1}.")
        if (
            not isinstance(options, list)
            or len(options) != len(item["options"])
            or not all(_valid_text(value, 200) for value in options)
        ):
            raise ApiError(400, f"Заполните варианты ответа на вопрос {index + 1}.")
        trimmed = [value.strip() for value in options]
        if len({value.lower() for value in trimmed}) != len(trimmed):
            raise ApiError(400, f"Варианты ответа на вопрос {index + 1} должны различаться.")
        changed = any(value != item["options"][position] for position, value in enumerate(trimmed))
        answer = question.get("answer", "missing")
        if answer is None:
            if changed:
                raise ApiError(400, f"Укажите верный вариант для вопроса {index + 1}.")
            answer = item["answer"]
        elif (
            not isinstance(answer, int)
            or isinstance(answer, bool)
            or not 0 <= answer < len(trimmed)
        ):
            raise ApiError(400, f"Укажите верный вариант для вопроса {index + 1}.")
        updated.append({
            **item, "text": text.strip(), "area": area.strip(), "options": trimmed, "answer": answer,
        })
    return updated


def _material(session: dict[str, Any], material_id: str, version: Any) -> dict[str, Any]:
    try:
        number = int(version)
    except (TypeError, ValueError):
        raise ApiError(404, "Версия материала не найдена.") from None
    for item in session["materials"]:
        if item["id"] == material_id and item["version"] == number and item["status"] != "private":
            return item
    raise ApiError(404, "Версия материала не найдена.")


def _owned_attempt(session: dict[str, Any], attempt_id: str) -> dict[str, Any]:
    for attempt in session["attempts"]:
        if attempt["id"] == attempt_id:
            return attempt
    raise ApiError(404, "Попытка не найдена в текущем профиле.")


@router.get("/bootstrap")
async def bootstrap(request: Request) -> dict[str, Any]:
    session = _session(request)
    fixtures = _settings(request).demo_fixtures
    source = request.app.state.vacancy_source
    try:
        quiz_skills = quiz.skills_with_sources(request.app.state.rag)
    except RagUnavailable:
        quiz_skills = []
    return {
        "profile": model.public_profile(session),
        "directions": catalog.DIRECTIONS,
        "roles": [
            {
                **role,
                "criteria": not fixtures or any(
                    item["roleId"] == role["id"]
                    and item["type"] == "criterion"
                    and item["status"] == "published"
                    for item in session["materials"]
                ),
                **({} if fixtures else {"criteriaStatus": "reference"}),
            }
            for role in _roles(request).values()
        ],
        "levels": catalog.LEVELS,
        "dimensions": catalog.DIMENSIONS,
        "skills": _skills(request),
        "esco": catalog.ESCO,
        "regions": _regions(request),
        "formats": catalog.FORMATS,
        "experience": catalog.EXPERIENCE,
        **({} if fixtures else {"claimScale": "binary"}),
        "checks": model.published_checks(session),
        "snapshot": catalog.SNAPSHOT if fixtures else (source or {"mode": "live"}),
        "knowledgeMode": "rag",
        "quizDraftSkills": quiz_skills,
        "editor": {"mode": "demo" if fixtures else "local", "available": _settings(request).editor_available},
    }


@router.get("/profile")
async def get_profile(request: Request) -> dict[str, Any]:
    return model.public_profile(_session(request))


@router.patch("/profile")
async def patch_profile(request: Request) -> dict[str, Any]:
    payload = await read_body(request)
    return _change_profile(request, lambda profile: _apply_profile_patch(request, profile, payload))


def _apply_profile_patch(request: Request, profile: dict, payload: dict) -> None:
    if "roleId" in payload and (
        not isinstance(payload["roleId"], str) or payload["roleId"] not in _roles(request)
    ):
        raise ApiError(400, "Выберите роль из каталога.")
    if "region" in payload and payload["region"] not in _regions(request):
        raise ApiError(400, "Выберите регион из списка.")
    if "format" in payload and payload["format"] not in catalog.FORMATS:
        raise ApiError(400, "Выберите формат из списка.")

    claim = payload.get("claim")
    if claim is not None:
        if not isinstance(claim, dict):
            raise ApiError(400, "Навык отсутствует в каталоге роли.")
        skill_id, rank = claim.get("id"), claim.get("rank", "missing")
        active_role = _roles(request).get(payload.get("roleId", profile["roleId"]))
        if active_role is None or skill_id not in active_role["skillIds"]:
            raise ApiError(400, "Навык отсутствует в каталоге роли.")
        if "known" in claim:
            if type(claim["known"]) is not bool or "rank" in claim:
                raise ApiError(400, "Выберите «Знаю» или «Не знаю».")
            rank = model.KNOWN_RANK if claim["known"] else None
        if rank is not None and (
            not isinstance(rank, int)
            or isinstance(rank, bool)
            or not 0 <= rank < len(catalog.EXPERIENCE)
        ):
            raise ApiError(400, "Выберите опыт из списка.")
        if rank is not None and not _settings(request).demo_fixtures:
            rank = model.KNOWN_RANK
        resume.update_claim(profile, skill_id, rank)

    for key in ("roleId", "region", "format"):
        if key in payload:
            profile[key] = payload[key]

    resume.edit_profile(profile, payload, _skills(request))


def _change_profile(request: Request, change: Callable[[dict], None]) -> dict[str, Any]:
    def apply(session: dict) -> dict:
        if not _settings(request).demo_fixtures:
            model.remove_demo_data(session)
            model.normalize_binary_claims(session)
        model.add_learning_checks(session)
        profile = session["profile"]
        change(profile)
        profile["revision"] += 1
        return model.public_profile(session)

    if request.state.session_new:
        # A first request may upload directly, before any session cookie exists.
        session = copy.deepcopy(_session(request))
        result = apply(session)
        request.state.session_state = session
        return result
    result = request.app.state.store.change(request.state.session_id, apply)
    if result is None:
        raise ApiError(409, "Сессия изменилась. Откройте профиль ещё раз.")
    request.state.session_committed = True
    return result


@router.put("/profile/resume")
async def put_resume(request: Request) -> dict[str, Any]:
    data = await _bounded_body(request, resume.MAX_UPLOAD_BYTES, "Файл резюме должен быть не больше 5 МБ.")
    skills = _skills(request)
    filename = request.query_params.get("filename", "")
    result = await run_in_threadpool(resume.analyze, filename, data, skills)
    if not (result["skills"] or result["experienceText"] or result["experienceMonths"] is not None):
        raise ApiError(422, "Не удалось выделить навыки или опыт. Добавьте их вручную или уточните текст.")
    return _change_profile(request, lambda profile: resume.replace(profile, result, skills))


@router.delete("/profile/resume")
async def delete_resume(request: Request) -> dict[str, Any]:
    return _change_profile(request, lambda profile: resume.replace(profile, None, _skills(request)))


@router.delete("/profile")
async def delete_profile(request: Request) -> dict[str, Any]:
    service = request.app.state.sessions
    session_id, state = service.rotate(request)
    request.state.session_id = session_id
    request.state.session_state = state
    request.state.session_new = True
    return model.public_profile(state)


@router.get("/market")
async def get_market(request: Request) -> dict[str, Any]:
    session = _session(request)
    profile = session["profile"]
    role_id = request.query_params.get("roleId")
    if role_id is None:
        role_id = profile["roleId"]
    region = request.query_params.get("region")
    if region is None:
        region = profile["region"]
    work_format = request.query_params.get("format")
    if work_format is None:
        work_format = profile["format"]
    modes = {"demo", "live"} if _settings(request).demo_fixtures else {"live"}
    mode = request.query_params.get("mode", "demo" if "demo" in modes else "live")

    if role_id and catalog.get_role(role_id) is None:
        raise ApiError(400, "Роль отсутствует в каталоге.")
    if (
        region not in _regions(request)
        or work_format not in catalog.FORMATS
        or mode not in modes
    ):
        raise ApiError(400, "Проверьте условия поиска.")
    source = request.app.state.vacancy_source
    jobs = request.app.state.live_jobs.values()
    if mode == "live" and source is not None:
        if is_stale(source):
            source = {**source, "stale": True}
        jobs = (
            {**job, "status": "stale"} if job["status"] == "active" and job_is_stale(job) else job
            for job in jobs
        )
    return model.market(
        session, role_id, {"region": region, "format": work_format}, mode,
        live_source=source, live_jobs=jobs,
    )


def _find_vacancy(request: Request, vacancy_id: str) -> dict[str, Any]:
    job = catalog.get_vacancy(vacancy_id) if _settings(request).demo_fixtures else None
    if job is not None:
        return job
    job = request.app.state.live_jobs.get(vacancy_id)
    if job is None:
        raise ApiError(404, "Вакансия не найдена.")
    if job["status"] == "active" and job_is_stale(job):
        return {**job, "status": "stale"}
    return job


@router.get("/vacancies/{vacancy_id}")
async def get_vacancy(request: Request, vacancy_id: str) -> dict[str, Any]:
    job = _find_vacancy(request, vacancy_id)
    session = _session(request)
    evidence = model.get_evidence(session, job["roleId"])
    comparison = model.job_match(session, job["requirements"], job["roleId"], evidence)
    coverage = model.live_skill_coverage(session["profile"], job, model.confirmed_topics(evidence)) if job["mode"] == "live" else None
    return {
        **{key: value for key, value in job.items() if key != "description"},
        **({"hasDescription": True} if job.get("description") or job["id"].startswith("habr-") else {}),
        **comparison, **model.listed_skill_overlap(session, job),
        **({"skillCoverage": coverage} if coverage else {}),
        "explanation": model.explanation(job, comparison),
    }


@router.get("/vacancies/{vacancy_id}/description")
async def get_vacancy_description(request: Request, vacancy_id: str) -> dict[str, Any]:
    job = _find_vacancy(request, vacancy_id)
    if job.get("description"):
        return {
            "text": job["description"], "skills": job.get("descriptionSkills", []),
            "source": job["source"], "url": job["url"],
        }
    if not job["id"].startswith("habr-") or not job.get("url"):
        raise ApiError(404, "Для этого источника полное описание доступно в оригинале.")
    try:
        body = await run_in_threadpool(fetch_description, job["url"])
    except DescriptionUnavailable as error:
        raise ApiError(503, "Описание недоступно. Попробуй ещё раз или открой оригинал.") from error
    matcher = SkillMentions(item["name"] for item in _skills(request).values())
    return {
        "text": body,
        "skills": matcher.find(body, job.get("listedSkills", [])),
        "source": job["source"],
        "url": job["url"],
    }


@router.post("/vacancies/{vacancy_id}/letter")
async def post_letter(request: Request, vacancy_id: str) -> dict[str, Any]:
    job = _find_vacancy(request, vacancy_id)
    payload = await read_body(request)
    facts = payload.get("facts")
    if not isinstance(facts, list):
        raise ApiError(400, "Выберите факты для письма.")
    return {"text": model.make_letter(
        job, _session(request), facts, _roles(request), _skills(request),
        binary_claims=not _settings(request).demo_fixtures,
    )}


@router.get("/vacancies/{vacancy_id}/requirements/{skill_id}/next-step")
async def get_next_step(request: Request, vacancy_id: str, skill_id: str) -> dict[str, Any]:
    job = _find_vacancy(request, vacancy_id)
    session = _session(request)
    if job["status"] != "active" or session["profile"]["roleId"] != job["roleId"]:
        return {"state": "not-applicable"}

    comparison = model.job_match(session, job["requirements"], job["roleId"])
    row = next((item for item in comparison["match"]["rows"] if item["id"] == skill_id), None)
    if row is None:
        raise ApiError(404, "Требование не найдено.")
    if not (row["declared"] or row["checked"]):
        return {"state": "unknown"}
    if not model.has_skill_gap(row):
        return {"state": "not-applicable"}

    service = request.app.state.rag
    role = catalog.get_role(job["roleId"])
    try:
        result = await run_in_threadpool(
            service.next_step, role["name"], catalog.skill_name(skill_id), skill_id, row["topic"],
        )
    except (RagUnavailable, LlmUnavailable):
        return {"state": "unavailable"}
    if result.refused:
        return {"state": "insufficient-context"}
    return {
        "state": "ready",
        "text": result.text,
        "sources": result.sources,
        "roleId": job["roleId"],
        "skillId": skill_id,
        "topic": row["topic"],
        "profileRevision": comparison["profileRevision"],
        "vacancyVersion": job["snapshotVersion"],
    }


@router.get("/criteria/{role_id}")
async def get_criteria(request: Request, role_id: str) -> list[dict[str, Any]]:
    role = catalog.get_role(role_id)
    if role is None:
        raise ApiError(404, "Роль не найдена.")
    session = _session(request)
    custom = [
        item
        for item in session["materials"]
        if item["roleId"] == role_id
        and item["type"] == "criterion"
        and item["status"] == "published"
    ]
    if _settings(request).demo_fixtures:
        return custom
    overrides = {item["level"]: item for item in custom}
    return [overrides.get(item["level"], item) for item in calculated_criteria(session, role)]


@router.post("/checks/{check_id}/attempts")
async def start_attempt(request: Request, check_id: str) -> dict[str, Any]:
    session = _session(request)
    profile = session["profile"]
    role_id = profile["roleId"]
    payload = await read_body(request)
    return_to = payload.get("returnTo")
    if not (isinstance(return_to, str) and _RETURN_TO.fullmatch(return_to)):
        return_to = "#/checks"

    existing = next(
        (
            item
            for item in session["attempts"]
            if item["checkId"] == check_id and item["roleId"] == role_id and not item["result"]
        ),
        None,
    )
    bank = model.attempt_material(session, existing) if existing is not None else next(
        (
            item
            for item in session["materials"]
            if item["id"] == check_id
            and item["roleId"] == role_id
            and item["type"] == "quiz"
            and item["status"] == "published"
        ),
        None,
    )
    if bank is None:
        raise ApiError(404, "Проверка для выбранной роли недоступна.")
    if not _settings(request).demo_fixtures and bank["skillId"] not in profile["claims"]:
        raise ApiError(409, "Отметьте «Знаю» у навыка, чтобы начать проверку.")
    if existing is not None:
        existing["returnTo"] = return_to
        return model.public_attempt(session, existing)

    return _new_attempt(session, bank, return_to)


def _new_attempt(session: dict, bank: dict, return_to: str) -> dict:
    attempt = {
        "id": uuid.uuid4().hex,
        "checkId": bank["id"],
        "roleId": bank["roleId"],
        "revision": bank["version"],
        "answers": {},
        "result": None,
        "returnTo": return_to,
    }
    session["attempts"].append(attempt)
    return model.public_attempt(session, attempt)


def _in_progress_generated(session: dict, role_id: str, skill_id: str) -> dict | None:
    for attempt in reversed(session["attempts"]):
        if attempt["roleId"] == role_id and not attempt["result"]:
            bank = model.attempt_material(session, attempt)
            if bank and bank["status"] == "private" and bank["skillId"] == skill_id:
                return model.public_attempt(session, attempt)
    return None


def _previous_questions(session: dict, skill_id: str) -> tuple[str, ...]:
    attempted = {(attempt["checkId"], attempt["revision"]) for attempt in session["attempts"]}
    return tuple(
        question["text"]
        for material in session["materials"]
        if material.get("skillId") == skill_id and (material["id"], material["version"]) in attempted
        for question in material.get("questions", [])
    )


@router.post("/checks/ai-attempts", status_code=201)
async def generate_ai_attempt(request: Request) -> dict[str, Any]:
    payload = await read_body(request)
    return_to = payload.get("returnTo")
    return await _generate_ai_attempt(request, payload.get("skillId"), return_to, from_chat=return_to == "#/chat")


async def _generate_ai_attempt(
    request: Request, skill_id: Any, return_to: Any = "#/skills", *, from_chat: bool = False,
) -> dict[str, Any]:
    if _settings(request).demo_fixtures:
        raise ApiError(404, "Генерация проверок доступна в рабочем режиме.")
    session = _session(request)
    role_id = session["profile"]["roleId"]
    role = _roles(request).get(role_id)
    public_skills = request.app.state.market_skills.skills
    if role is None:
        raise ApiError(400, "Выбери целевую роль в профиле, чтобы сохранить результат теста.")
    if not isinstance(skill_id, str) or skill_id not in public_skills or (not from_chat and skill_id not in role["skillIds"]):
        raise ApiError(400, "Выбери навык, для которого в базе есть учебные материалы.")
    if skill_id not in session["profile"]["claims"]:
        raise ApiError(409, "Отметь «Знаю» у навыка, чтобы составить тест.")
    if existing := _in_progress_generated(session, role_id, skill_id):
        request.state.session_committed = True
        return existing
    skill = public_skills[skill_id]["name"]
    for trial in range(2):
        try:
            questions, sources = await run_in_threadpool(
                quiz.generate_verified, request.app.state.rag, role["name"], skill_id, skill,
                _previous_questions(session, skill_id),
            )
            break
        except (RagUnavailable, LlmUnavailable):
            raise ApiError(503, "База знаний или модель временно недоступны.") from None
        except quiz.RepeatedQuestions:
            raise ApiError(422, "Не удалось составить новые вопросы по навыку. Попробуй ещё раз.") from None
        except quiz.QuizDraftError:
            if from_chat and trial == 0:
                continue
            raise ApiError(502, "Не удалось проверить варианты ответов. Попробуй составить тест ещё раз.") from None
    if not questions:
        raise ApiError(422, "Для этого навыка пока мало учебных материалов для трёх вопросов.")
    if return_to != "#/chat" and not (isinstance(return_to, str) and _RETURN_TO.fullmatch(return_to)):
        return_to = "#/skills"
    material_id = f"practice-{uuid.uuid4().hex}"
    bank = {
        "id": material_id, "roleId": role_id, "skillId": skill_id, "type": "quiz",
        "status": "private", "version": 1, "bankVersion": material_id,
        "title": f"{skill} · проверка навыка",
        "checkTopic": sources[0]["topic"], "topic": sources[0]["title"],
        "source": sources[0]["version"], "sources": sources,
        "limit": "Три вопроса оценивают знание выбранной темы.", "minutes": 3, "questions": questions,
    }

    def save_attempt(latest: dict) -> dict:
        profile = latest["profile"]
        if profile["roleId"] != role_id or skill_id not in profile["claims"]:
            raise ApiError(409, "Роль или отметка навыка изменились. Вернись на карту.")
        if pending := _in_progress_generated(latest, role_id, skill_id):
            return pending
        if quiz.has_repeats(questions, _previous_questions(latest, skill_id)):
            raise ApiError(409, "История тестов обновилась. Нажми «Начать тест» ещё раз.")
        latest["materials"].append(bank)
        return _new_attempt(latest, bank, return_to)

    result = request.app.state.store.change(request.state.session_id, save_attempt)
    if result is None:
        raise ApiError(409, "Сессия изменилась. Открой карту навыков ещё раз.")
    request.state.session_committed = True
    return result


@router.get("/attempts/{attempt_id}")
async def get_attempt(request: Request, attempt_id: str) -> dict[str, Any]:
    session = _session(request)
    return model.public_attempt(session, _owned_attempt(session, attempt_id))


def _active_jobs(request: Request) -> list[dict]:
    return [
        job for job in request.app.state.live_jobs.values()
        if job["status"] == "active" and job.get("mode") == "live" and not job_is_stale(job)
    ]


@router.get("/statistics")
async def get_statistics(request: Request) -> dict[str, Any]:
    from . import assistant_market

    return await run_in_threadpool(assistant_market.statistics, _session(request), _active_jobs(request))


@router.post("/assistant")
async def chat_assistant(request: Request) -> dict[str, Any]:
    payload = await read_body(request)
    message = payload.get("message")
    if not isinstance(message, str) or not message.strip() or len(message) > 1600:
        raise ApiError(400, "Введи сообщение до 1600 символов.")
    message = message.strip()
    session = _session(request)
    raw_history = payload.get("history")
    legacy_history = [
        {"role": item["role"], "content": item["text"].strip()[:600]}
        for item in raw_history[-6:]
        if isinstance(item, dict) and item.get("role") in ("user", "assistant")
        and isinstance(item.get("text"), str) and item["text"].strip()
    ] if isinstance(raw_history, list) else []
    history = session.get("assistantHistory") or legacy_history
    result, memory = await _assistant_reply(request, message, history)

    def remember(latest: dict) -> dict:
        latest.update(memory)
        latest["assistantHistory"] = [
            *latest.get("assistantHistory", legacy_history),
            {"role": "user", "content": message[:800]},
            {"role": "assistant", "content": _assistant_summary(result)},
        ][-16:]
        return result

    if request.state.session_new:
        remember(session)
    elif request.app.state.store.change(request.state.session_id, remember) is not None:
        request.state.session_committed = True
    return result


def _assistant_summary(result: dict) -> str:
    text = result["answer"]
    cards = result.get("vacancies", [])
    if cards:
        text += "\n" + "\n".join(
            f"{number}. {card['title']} · {card['company']}" for number, card in enumerate(cards, 1)
        )
    return text[:800]


async def _assistant_reply(
    request: Request, message: str, history: list[dict[str, str]],
) -> tuple[dict, dict]:
    session = _session(request)
    normalized = knowledge_market.key(message)
    kind = knowledge_market.intent(normalized)
    quiz_request = (kind == "quiz" and re.search(r"\b(?:тест|квиз|вопросы|вопроса)\b", normalized)) or re.search(
        r"\b(?:пройти|пройду|запусти|начни|пройдем|проведи|сделай|хочу)\s+(?:мне\s+)?(?:тест|квиз)\b"
        r"|^(?:(?:а\s+)?теперь\s+|давай\s+)?(?:тест|квиз)\b"
        r"|\b(?:проверь|проверить)\s+(?:меня|мои знания|навык)\b", normalized,
    )
    if quiz_request:
        skills = _skills(request)
        identifier = knowledge_market.skill_for(normalized, skills)
        if not identifier and re.search(r"\b(?:по нему|по ней|по этому навыку)\b", normalized):
            topic = next((item["content"] for item in reversed(history) if item["role"] == "user"), "")
            identifier = knowledge_market.skill_for(knowledge_market.key(topic), skills)
        if not identifier:
            return {"answer": "Укажи название навыка. Например: «Составь тест по Python».", "answerMode": "data"}, {}
        try:
            attempt = await _generate_ai_attempt(request, identifier, "#/chat", from_chat=True)
        except ApiError as error:
            return {"answer": error.message, "answerMode": "data", "skillId": identifier}, {}
        return {
            "answer": f"Ответь на три вопроса по навыку «{skills[identifier]['name']}».",
            "answerMode": "rag", "attempt": attempt, "sources": attempt.get("sources", []),
        }, {}

    reference = assistant_market.vacancy_reference(normalized, session)
    if reference is not None:
        result, job_id = assistant_market.referenced_vacancy(reference, normalized, session, _active_jobs(request))
        return result, {"assistantFocus": job_id} if job_id else {}

    previous = session.get("assistantSearch")
    archive = request.app.state.vacancy_archive
    if archive.requested(normalized):
        role_id = (previous or {}).get("roleId") or session["profile"]["roleId"]
        result = await run_in_threadpool(
            archive.answer, message, role_id, request.app.state.rag, history,
        )
        return result, {}

    market_query = re.search(
        r"\b(?:сколько\s+(?:зарабатыва\w*|(?:есть\s+)?вакансий)|каки[ея]\s+зарплат\w*"
        r"|о\s+рынке|статистик\w*|насколько\s+я\s+подхож\w*)\b",
        normalized,
    )
    if market_query:
        inherited = previous if re.match(r"^а\s+|^и\s+", normalized) else None
        filters = assistant_market.parse_search(message, session["profile"], _regions(request), inherited)
        result = await run_in_threadpool(assistant_market.market_answer, session, _active_jobs(request), filters)
        return result, {}

    more = re.fullmatch(r"(?:а\s+)?(?:(?:покажи|найди)\s+)?еще(?:\s+вакансии)?[!.?]*", normalized)
    filter_command = re.match(
        r"^(?:а\s+)?(?:только|без\s+(?:опыта|фильтра)|от\s+\d|удален|гибрид|офис|любой\s+|любая\s+зарплата"
        r"|все\s+грейды|junior\b|middle\b|senior\b|джун\b|мидл\b|сеньор\b)", normalized,
    )
    follow_up = previous and (more or filter_command or assistant_market.is_filter_fragment(normalized, _regions(request), _skills(request)))
    if kind in {"vacancies", "vacancy_search"} or follow_up or re.match(r"^ваканси[ияю]\b", normalized):
        filters = assistant_market.parse_search(
            message, session["profile"], _regions(request), previous if follow_up else None,
        )
        filters["offset"] = previous.get("offset", 0) + 8 if more and previous else 0
        filters["query"] = previous.get("query", message) if follow_up else message
        jobs = _active_jobs(request)
        try:
            hits = await run_in_threadpool(
                request.app.state.rag.retrieve_live, filters["query"], "vacancy", filters["roleId"], len(jobs),
            )
        except RagUnavailable:
            hits = []
        evidence = {hit.id: hit.score for hit in hits}
        skill_phrase = re.search(r"\b(?:со?\s+|навыком\s+)([^,;!?]+)", normalized)
        if skill_phrase:
            found = knowledge_market.skill_for(skill_phrase[1], request.app.state.market_skills.skills)
            if found:
                filters["skillId"] = found
        elif follow_up and previous.get("skillId"):
            filters["skillId"] = previous["skillId"]
        result = await run_in_threadpool(
            assistant_market.vacancies, session, jobs, filters, evidence, filters.get("skillId"),
        )
        memory = {}
        if filters["roleId"]:
            memory["assistantSearch"] = filters
            if result["vacancies"] or not more:
                memory["assistantResults"] = [card["id"] for card in result["vacancies"]]
                memory["assistantFocus"] = None
        return result, memory

    return await _answer_knowledge(request, message, history), {}


@router.put("/attempts/{attempt_id}/answers/{index}")
async def put_answer(request: Request, attempt_id: str, index: str) -> dict[str, Any]:
    session = _session(request)
    attempt = _owned_attempt(session, attempt_id)
    if attempt["result"]:
        raise ApiError(409, "Попытка уже завершена.")
    payload = await read_body(request)
    position = _index(index)
    material = model.attempt_material(session, attempt)
    questions = material["questions"] if material else []
    question = questions[position] if 0 <= position < len(questions) else None
    option = payload.get("option", "missing")
    if (
        question is None
        or not isinstance(option, int)
        or isinstance(option, bool)
        or not 0 <= option <= len(question["options"])
    ):
        raise ApiError(400, "Выберите ответ из списка.")
    attempt["answers"][position] = option
    return model.public_attempt(session, attempt)


@router.post("/attempts/{attempt_id}/finish")
async def finish_attempt(request: Request, attempt_id: str) -> dict[str, Any]:
    session = _session(request)
    attempt = _owned_attempt(session, attempt_id)
    material = model.attempt_material(session, attempt)
    if material is None:
        raise ApiError(409, "Версия банка вопросов недоступна.")
    questions = material["questions"]
    if not attempt["result"]:
        if len(attempt["answers"]) != len(questions):
            raise ApiError(409, "Ответьте на все вопросы или выберите «Не знаю».")
        areas = []
        for position, question in enumerate(questions):
            answer = attempt["answers"].get(position)
            if answer == question["answer"]:
                status = "correct"
            elif answer == len(question["options"]):
                status = "unknown"
            else:
                status = "incorrect"
            areas.append({"name": question["area"], "status": status})
        attempt["result"] = {
            "date": model.portal_date(),
            "total": len(questions),
            "correct": sum(1 for area in areas if area["status"] == "correct"),
            "areas": areas,
        }
        session["profile"]["revision"] += 1
    return {**model.public_attempt(session, attempt), "profile": model.public_profile(session)}


@router.get("/editor/materials")
async def editor_materials(request: Request) -> list[dict[str, Any]]:
    return [_public_material(item) for item in _session(request)["materials"] if item["status"] != "private"]


@router.post("/editor/quiz-drafts", status_code=201)
async def create_quiz_draft(request: Request) -> dict[str, Any]:
    if not _settings(request).editor_available:
        raise ApiError(403, "Редакция недоступна.")
    payload = await read_body(request)
    role_id, skill_id = payload.get("roleId"), payload.get("skillId")
    role = _roles(request).get(role_id) if isinstance(role_id, str) else None
    if role is None or not isinstance(skill_id, str) or skill_id not in role["skillIds"]:
        raise ApiError(400, "Выберите роль и навык из её каталога.")
    skill = _skills(request)[skill_id]["name"]
    try:
        questions, sources = await run_in_threadpool(
            quiz.generate, request.app.state.rag, role["name"], skill_id, skill,
        )
    except (RagUnavailable, LlmUnavailable):
        raise ApiError(503, "База знаний или модель временно недоступны.") from None
    except quiz.QuizDraftError:
        raise ApiError(502, "Модель не собрала корректный тест. Попробуйте ещё раз.") from None
    if not questions:
        raise ApiError(422, "Для этого навыка пока недостаточно материалов в базе знаний.")
    session = _session(request)
    if not request.state.session_new:
        latest = request.app.state.store.get(request.state.session_id)
        if latest is None:
            raise ApiError(409, "Сессия изменилась. Откройте редакцию повторно.")
        if not _settings(request).demo_fixtures:
            model.remove_demo_data(latest)
            model.normalize_binary_claims(latest)
        model.add_learning_checks(latest)
        request.state.session_state = session = latest
    material_id = f"rag-{uuid.uuid4().hex}"
    material = {
        "id": material_id, "roleId": role_id, "level": None, "type": "quiz", "version": 1,
        "status": "draft", "date": model.portal_date(),
        "checkTopic": sources[0]["topic"], "skillId": skill_id,
        "title": f"{skill}: короткая проверка", "topic": sources[0]["title"], "bankVersion": material_id,
        "limit": "Проверяет только выбранную тему.", "minutes": 3, "content": [],
        "source": sources[0]["version"],
        "rights": (
            "Фрагмент Википедии распространяется по CC BY-SA 4.0. Сведения об авторах доступны в истории статьи."
            if sources[0].get("licenseUrl")
            else "Новые формулировки по указанным источникам. Требуется редакторская проверка."
        ),
        "sources": sources, "questions": questions, "answersReviewed": False,
    }
    session["materials"].append(material)
    return _public_material(material)


@router.post("/editor/materials/{material_id}/{version}/fork")
async def fork_material(request: Request, material_id: str, version: str) -> dict[str, Any]:
    session = _session(request)
    material = _material(session, material_id, version)
    if material["status"] not in {"published", "retired"}:
        raise ApiError(409, "Новая версия доступна после публикации материала.")
    if any(
        item["id"] == material_id and item["status"] in {"draft", "review"}
        for item in session["materials"]
    ):
        raise ApiError(409, "У материала уже есть версия в работе.")
    following = (
        max(item["version"] for item in session["materials"] if item["id"] == material_id) + 1
    )
    draft = {
        **copy.deepcopy(material),
        "version": following,
        "status": "draft",
        "date": model.portal_date(),
    }
    session["materials"].append(draft)
    return _public_material(draft)


@router.patch("/editor/materials/{material_id}/{version}")
async def patch_material(request: Request, material_id: str, version: str) -> dict[str, Any]:
    session = _session(request)
    material = _material(session, material_id, version)
    if material["status"] != "draft":
        raise ApiError(409, "Редактировать можно только черновик материала.")
    payload = await read_body(request)
    if not (_valid_text(payload.get("source"), 1000) and _valid_text(payload.get("rights"), 1000)):
        raise ApiError(400, "Заполните источник и права, до 1000 символов в каждом поле.")
    if material["type"] == "quiz":
        previous = material["questions"]
        submitted = payload.get("questions")
        updated = _edit_questions(previous, submitted)
        if "answersReviewed" in material:
            checked = all(item.get("answer") is not None for item in submitted)
            material["answersReviewed"] = checked or (material["answersReviewed"] and updated == previous)
        material["questions"] = updated
    else:
        texts = payload.get("texts")
        values = [
            texts[index] if isinstance(texts, list) and index < len(texts) else None
            for index in range(len(catalog.DIMENSIONS))
        ]
        if not all(_valid_text(value, 1000) for value in values):
            raise ApiError(400, "Заполните все критерии, до 1000 символов в каждом поле.")
        material["content"] = [
            {"dimension": dimension, "text": value.strip()}
            for dimension, value in zip(catalog.DIMENSIONS, values, strict=True)
        ]
    material["source"] = payload["source"].strip()
    material["rights"] = payload["rights"].strip()
    material["date"] = model.portal_date()
    return _public_material(material)


@router.post("/editor/materials/{material_id}/{version}/status")
async def material_status(request: Request, material_id: str, version: str) -> dict[str, Any]:
    session = _session(request)
    material = _material(session, material_id, version)
    payload = await read_body(request)
    target = payload.get("status")
    transitions = {
        "draft": {"review"},
        "review": {"published", "draft"},
        "published": {"retired"},
    }
    if target not in transitions.get(material["status"], set()):
        raise ApiError(409, "Этот переход недоступен.")
    if target == "review" and material.get("answersReviewed") is False:
        raise ApiError(409, "Выберите правильный ответ для каждого вопроса по источникам.")
    if target == "published":
        for prior in session["materials"]:
            if prior["id"] == material_id and prior["status"] == "published":
                prior["status"] = "retired"
    material["status"] = target
    if target != "retired":
        material["date"] = model.portal_date()
    return _public_material(material)


def _index(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ApiError(400, "Выберите ответ из списка.") from None


async def ask(request: Request) -> dict[str, Any]:
    """Вопрос базе знаний: поиск BM25, ответ модели и источники."""
    payload = await read_body(request)
    question = payload.get("question")
    if not isinstance(question, str) or not question.strip() or len(question) > 600:
        raise ApiError(400, "Введи вопрос до 600 символов.")
    return await _answer_knowledge(request, question.strip())


async def _answer_knowledge(
    request: Request, question: str, history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    service = request.app.state.rag
    try:
        if not _settings(request).demo_fixtures:
            normalized = knowledge_market.key(question)
            kind = knowledge_market.intent(normalized)
            if kind == "quiz":
                return await _answer_quiz_question(request, question, normalized)
            if kind in {"vacancy_search", "esco", "practice", "skill"}:
                source_kind = "vacancy" if kind == "vacancy_search" else kind
                subject = (
                    knowledge_market.skill_for(normalized, _skills(request)) if kind in {"practice", "skill"}
                    else knowledge_market.role_for(normalized)
                )
                return await run_in_threadpool(service.answer, question, kind=source_kind, subject=subject, history=history)
            if kind in {"vacancies", "skills", "learning"}:
                jobs = [
                    job for job in request.app.state.live_jobs.values()
                    if job["status"] == "active" and not job_is_stale(job)
                ]
                if kind == "vacancies":
                    result = knowledge_market.recommendations(_session(request), jobs)
                else:
                    result = knowledge_market.role_skills(
                        normalized, _session(request), jobs, request.app.state.vacancy_source,
                        learning=kind == "learning",
                    )
                return await run_in_threadpool(service.answer_from_data, question, result, intent=kind)
        return await run_in_threadpool(service.answer, question, history=history)
    except LlmUnavailable as error:
        logger.warning("ask: модель недоступна (%s)", error)
        raise ApiError(503, "Модель временно недоступна. Попробуйте ещё раз.") from None


async def _answer_quiz_question(request: Request, question: str, normalized: str) -> dict:
    service = request.app.state.rag
    skills, roles = _skills(request), _roles(request)
    identifier = knowledge_market.skill_for(normalized, skills)
    if not identifier:
        return await run_in_threadpool(service.answer, question)
    available = [role for role in roles.values() if identifier in role["skillIds"]]
    role_id = knowledge_market.role_for(normalized, _session(request)["profile"]["roleId"])
    role = next((item for item in available if item["id"] == role_id), None)
    role = role or next(iter(available), None)
    skill = skills[identifier]["name"]
    try:
        questions, sources = await run_in_threadpool(
            quiz.generate, service, role["name"] if role else "IT", identifier, skill
        )
    except RagUnavailable:
        return await run_in_threadpool(service.general_answer, question)
    except quiz.QuizDraftError:
        questions = []
    if not questions:
        return await run_in_threadpool(service.answer, question)
    text = "\n".join(
        f"{index}. {item['text']} [{item['sourceId']}]"
        for index, item in enumerate(questions, 1)
    )
    return knowledge_market.answer(
        f"Вопросы для самопроверки · {skill}\n\n{text}", sources, skillId=identifier, answerMode="rag"
    )


async def ask_get() -> None:
    """Вопрос базе знаний принимается только методом POST."""
    raise ApiError(405, "Для вопроса используется POST.")


async def health() -> dict[str, str]:
    """Техническая проверка живости процесса."""
    return {"status": "ok"}
