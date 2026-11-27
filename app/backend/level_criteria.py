"""Versioned role rubrics and deterministic coverage from available evidence."""

from __future__ import annotations

from . import catalog, model

VERSION = "levels-v1"
PUBLISHED = "2026-11-27"
WORK = {
    "frontend": ("компонент интерфейса", "пользовательский сценарий"),
    "backend": ("серверный обработчик", "контракт API и хранение данных"),
    "mobile": ("экран мобильного приложения", "сценарий на нескольких устройствах"),
    "qa": ("набор проверок", "регрессия по рискам релиза"),
    "devops": ("изменение конфигурации", "поставка и эксплуатация сервиса"),
    "security": ("проверка настройки защиты", "снижение риска системы"),
    "analyst": ("запрос к данным", "проверяемый аналитический вывод"),
    "ml": ("проверка качества модели", "эксперимент с оценкой модели"),
    "designer": ("прототип интерфейса", "проверка продуктового сценария"),
    "pm": ("продуктовая гипотеза", "решение о развитии продукта"),
    "lead": ("небольшое техническое решение", "проектирование и выпуск изменений командой"),
}

LEVELS = {
    "Intern": (
        2,
        "по инструкции и с сопровождением",
        "регулярно сверяется с наставником",
        "сообщает о затруднениях",
        "обсуждает результат с наставником",
    ),
    "Junior": (
        3,
        "для типового случая с ревью",
        "уточняет требования и проверяет результат",
        "отвечает за свою задачу",
        "делится контекстом с командой",
    ),
    "Middle": (
        5,
        "самостоятельно от постановки до проверки",
        "выбирает подход и обосновывает его",
        "учитывает риски и сопровождение",
        "предлагает локальные улучшения команды",
    ),
    "Senior": (
        None,
        "с учётом сложных ограничений",
        "сравнивает подходы и снижает неопределённость",
        "управляет рисками за пределами отдельной задачи",
        "развивает практику нескольких участников",
    ),
    "Lead": (
        None,
        "с учётом результата команды",
        "согласует решения и распределяет работу",
        "отвечает за устойчивость поставки команды",
        "развивает людей и меняет процессы",
    ),
}


def for_role(session: dict, role: dict) -> list[dict]:
    role_id = role["id"]
    task, scope = WORK[role_id]
    relevant = session["profile"]["roleId"] == role_id
    claims = session["profile"]["claims"] if relevant else {}
    checked = model.confirmed_topics(model.get_evidence(session, role_id)) if relevant else set()
    result = []
    for level in catalog.LEVELS:
        maximum, practice, autonomy, responsibility, influence = LEVELS[level]
        core = role["skillIds"][:maximum]
        labels = [catalog.skill_name(skill) for skill in core]
        knowledge = {
            "required": len(core),
            "declared": sum(skill in claims for skill in core),
            "withConfirmedTopic": sum(skill in checked for skill in core),
            "skills": labels,
        }
        task_name = task if level in {"Intern", "Junior"} else scope
        parts = (
            (f"Темы для ориентира: {', '.join(labels)}.", "measurable"),
            (f"Выполняет задачу «{task_name}» {practice}.", "no-evidence"),
            (f"В работе по роли {autonomy}.", "no-evidence"),
            (f"В работе по роли {responsibility}.", "no-evidence"),
            (f"В работе по роли {influence}.", "no-evidence"),
        )
        result.append(
            {
                "id": f"levels-{role_id}-{level.casefold()}",
                "roleId": role_id,
                "type": "criterion",
                "status": "published",
                "level": level,
                "source": "Ориентир SalarySense",
                "version": VERSION,
                "date": PUBLISHED,
                "knowledge": knowledge if relevant else None,
                "content": [
                    {"dimension": dimension, "text": text, "assessment": assessment}
                    for dimension, (text, assessment) in zip(catalog.DIMENSIONS, parts, strict=True)
                ],
            }
        )
    return result
