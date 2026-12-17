"""Extract advertised requirements and experience with source excerpts."""

from __future__ import annotations

import re
from decimal import Decimal

from .vacancy_description import SkillMentions, redact_contacts

EVIDENCE_VERSION = 1
_BREAK = re.compile(r"[\n;●•▪]+|(?<=[.!?])\s+(?=[А-ЯЁA-Z])")
_REQUIRED = re.compile(
    r"^(?:(?:обязательные |основные )?требования(?: к (?:кандидату|соискателю))?|"
    r"ожидания(?: от (?:вас|тебя))?|"
    r"что (?:мы )?(?:жд[её]м|ожидаем) от (?:вас|тебя)|что (?:важно|нужно) знать|"
    r"для нас важно|что важно|мы ожидаем|необходимые навыки|requirements)"
    r"(?:\s*[:?]\s*|$)(.*)$",
    re.I,
)
_OTHER = re.compile(
    r"^(?:задачи|обязанности|условия|плюсы|что (?:предстоит|мы предлагаем|"
    r"нужно делать|будешь делать)|skills|responsibilities|benefits|"
    r"навыки|специализации|контакты)(?:\s*[:?]|$)",
    re.I,
)
_OPTIONAL_HEADING = re.compile(
    r"^(?:(?:будет|будут) плюсом|желательно|преимуществом будет|"
    r"будет преимуществом|nice to have)(?:\s*[:?]|$)", re.I
)
_REQUIREMENT_LINE = re.compile(
    r"^(?:опыт(?:\s|:)|стаж(?:\s|:)|без опыта\b|знани[ея]\b|понимание\b|"
    r"умение\b|владение\b|обязательн\w*\b|необходим\w*\b|"
    r"knowledge of\b|experience (?:with|in|of)\b)",
    re.I,
)
_OPTIONAL = re.compile(
    r"\b(?:будет плюсом|будет преимуществом|желательно|не обязательно|"
    r"необязательно|nice to have|a plus)\b", re.I
)
_NO_EXPERIENCE = re.compile(
    r"\b(?:без опыта(?: работы)?|опыт(?: работы)? не (?:требуется|обязателен)|"
    r"no (?:work )?experience (?:required|needed))\b", re.I
)
_EXPERIENCE_CONTEXT = re.compile(r"\b(?:опыт\w*|стаж\w*|experience)\b", re.I)
_WORK_CONTEXT = re.compile(r"\b(?:работы|разработки|тестирования|проектирования)\b", re.I)
_EXPERIENCE_HEADING = re.compile(
    r"^(?:(?:требуемый )?опыт(?: работы| в годах)?|experience)\s*:", re.I
)
_NUM = r"\d{1,2}(?:[.,]\d{1,2})?"
_UNIT = r"(?:лет|год(?:а|ов)?|г\.|месяц(?:а|ев)?|мес\.?|years?|yrs?\.?|months?)"
_DURATION = re.compile(
    rf"(?<![\w.,])(?:(от|до|не менее|не более|более|свыше|минимум|"
    rf"at least|at most|up to)\s+)?({_NUM})\s*\+?\s*"
    rf"(?:(?:({_UNIT})\s*)?(?:[–—-]|до|to)\s*({_NUM})\s*)?"
    rf"({_UNIT})(?!\w)", re.I
)
_YEAR = re.compile(r"^(?:лет|год|г\.|year|yr)", re.I)
_WORD_DURATION = re.compile(r"\b(от|до|не менее|не более)\s+(полугода|года)\b", re.I)
_UNITLESS = re.compile(
    rf"(?:(от|до)\s+)?({_NUM})(?:\s*(?:[–—-]|до)\s*({_NUM}))?", re.I
)


def _passages(body: str) -> list[str]:
    return [part for raw in _BREAK.split(body) if (part := raw.strip(" –—-\t"))]


def _requirement_lines(body: str) -> list[str]:
    lines = []
    section = None
    for line in _passages(body):
        if heading := _REQUIRED.match(line):
            section = "requirements"
            line = heading[1]
        elif _OTHER.match(line):
            section = None
            continue
        elif _OPTIONAL_HEADING.match(line):
            section = "optional"
            continue
        if line and (
            section == "requirements" or (section is None and _REQUIREMENT_LINE.match(line))
        ):
            lines.append(line)
    return lines


def _months(raw: str, unit: str) -> int:
    return round(Decimal(raw.replace(",", ".")) * (12 if _YEAR.match(unit) else 1))


def _duration_bounds(match: re.Match) -> tuple[int | None, int | None] | None:
    direction, number, first_unit, upper, unit = match.groups()
    value = _months(number, first_unit or unit)
    end = _months(upper, unit) if upper is not None else None
    if end is not None:
        return (value, end) if end >= value and direction not in {"до", "не более"} else None
    if direction and direction.casefold() in {"до", "не более", "up to", "at most"}:
        return None, value
    if direction and direction.casefold() in {"более", "свыше"}:
        return value + 1, None
    # A single required amount is a minimum. A literal zero is distinct from absence.
    return value, None


def _structured_bounds(raw: str) -> tuple[int | None, int | None] | None:
    if _NO_EXPERIENCE.search(raw):
        return 0, None
    if match := _DURATION.fullmatch(raw):
        return _duration_bounds(match)
    if not (match := _UNITLESS.fullmatch(raw)):
        return None
    direction, number, upper = match.groups()
    value = _months(number, "год")
    if upper is not None:
        end = _months(upper, "год")
        return (value, end) if end >= value else None
    return (None, value) if direction and direction.casefold() == "до" else (value, None)


def _literal_bounds(line: str) -> tuple[int | None, int | None] | None:
    if _NO_EXPERIENCE.search(line):
        return 0, None
    context = _EXPERIENCE_CONTEXT.search(line)
    if not (context or _WORK_CONTEXT.search(line)):
        return None
    if match := _DURATION.search(line):
        if context or match.start() == 0:
            return _duration_bounds(match)
        return None
    if match := _WORD_DURATION.search(line):
        direction, unit = match.groups()
        months = 6 if unit.casefold() == "полугода" else 12
        return (None, months) if direction.casefold() in {"до", "не более"} else (months, None)
    return None


def _experience(lines: list[str], structured: str) -> dict:
    candidates = []
    headings = []
    for line in lines:
        if _OPTIONAL.search(line) or not (bounds := _literal_bounds(line)):
            continue
        item = (*bounds, line)
        candidates.append(item)
        if _EXPERIENCE_HEADING.match(line):
            headings.append(item)
    evidence = list(dict.fromkeys(item[2] for item in candidates))
    if bounds := _structured_bounds(structured):
        minimum, maximum = bounds
        evidence.insert(0, f"requirement.experience: {structured}")
    else:
        selected = headings or candidates
        minimum = max((item[0] for item in selected if item[0] is not None), default=None)
        maximum = selected[0][1] if len(selected) == 1 else None
    return {"minMonths": minimum, "maxMonths": maximum, "evidence": evidence}


def listing_evidence(
    body: str,
    mentions: SkillMentions,
    tags: list[str],
    *,
    requirements: str = "",
    structured_experience: str = "",
) -> dict:
    body = redact_contacts(body)[:24_000]
    lines = (
        _passages(redact_contacts(requirements)[:24_000]) if requirements else _requirement_lines(body)
    )
    required = [line for line in lines if not _OPTIONAL.search(line)]
    # A separately titled experience line can precede the requirements section.
    experience_lines = dict.fromkeys(
        [*required, *(line for line in _passages(body) if _EXPERIENCE_HEADING.match(line))]
    )
    return {
        "listingEvidenceVersion": EVIDENCE_VERSION,
        "descriptionSkills": mentions.find(body, tags),
        "requirementSkills": mentions.find("\n".join(required)),
        "requirementText": list(dict.fromkeys(required)),
        "experience": _experience(list(experience_lines), structured_experience),
    }
