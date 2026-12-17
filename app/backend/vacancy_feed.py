"""Bounded snapshots of public vacancies from the Work in Russia API."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from itertools import zip_longest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import UUID
from xml.etree import ElementTree

from . import catalog
from .config import Settings
from .vacancy_description import (
    DescriptionUnavailable,
    SkillMentions,
    fetch_description,
    plain_description,
    redact_contacts,
)
from .vacancy_evidence import EVIDENCE_VERSION, listing_evidence

API_URL = "http://opendata.trudvsem.ru/api/v1/vacancies"
SOURCE = "Работа России"
SOURCE_URL = "https://trudvsem.ru/"
HABR_SOURCE = "Хабр Карьера"
HABR_URL = "https://career.habr.com/"
HABR_RSS = f"{HABR_URL}vacancies/rss"
SCHEMA = 1
STALE_AFTER = timedelta(days=7)
PAGE_SIZE = 100
MAX_RESPONSE_BYTES = 8 * 1024 * 1024

# The API searches full text. A second check on the title prevents assignments
# based on a technology or another role mentioned only in the description.
ROLE_TERMS = {
    "frontend": (
        "frontend", "фронтенд", "front-end", "react разработчик", "разработчик react",
        "react developer", "angular developer",
    ),
    "backend": (
        "backend", "бэкенд", "бекенд", "back-end", "разработчик java", "java разработчик",
        "java developer", "python developer", "разработчик python", "python разработчик",
        "golang developer", "разработчик golang", "golang разработчик", "разработчик go",
        "go developer", "php developer", "разработчик php", "php разработчик",
    ),
    "mobile": (
        "mobile developer",
        "мобильный разработчик",
        "разработчик android",
        "android разработчик",
        "разработчик ios",
        "ios разработчик",
        "ios developer",
        "android developer",
        "kotlin android",
    ),
    "qa": (
        "qa", "aqa", "qaa", "инженер по тестированию", "инженер тестирования", "тестировщик",
        "по функциональному тестированию", "по нагрузочному тестированию", "отдела комплексного тестирования",
        "sdet", "test automation engineer", "software tester",
    ),
    "devops": ("devops", "девопс", "sre", "site reliability engineer"),
    "security": ("информационная безопасность", "информационной безопасности", "security engineer"),
    "analyst": ("аналитик данных", "data analyst"),
    "ml": ("ml инженер", "ml engineer", "машинного обучения"),
    "designer": ("продуктовый дизайнер", "product designer", "ux designer", "ux дизайнер"),
    "pm": ("продакт менеджер", "менеджер продукта", "product manager", "product owner"),
    "lead": ("tech lead", "технический лидер", "тимлид", "руководитель команды разработки"),
}
HABR_QUERIES = (
    "",
    "frontend",
    "React",
    "Angular",
    "backend",
    "Golang",
    "Python разработчик",
    "Java разработчик",
    "PHP разработчик",
    "android",
    "Kotlin",
    "iOS",
    "QA",
    "AQA",
    "SDET",
    "Junior QA",
    "тестировщик",
    "DevOps",
    "SRE",
    "информационная безопасность",
    "аналитик данных",
    "machine learning",
    "продуктовый дизайнер",
    "UX",
    "product manager",
    "product owner",
    "tech lead",
)
HABR_SPECIALTIES = {
    2: "backend", 3: "frontend", 5: "mobile", 10: "qa", 12: "qa", 22: "devops",
    34: "pm", 43: "analyst", 94: "designer", 125: "ml", 172: "security", 174: "security",
}
LEVEL_TAGS = {value.casefold(): value for value in catalog.LEVELS}
HABR_TITLE = re.compile(r"Требуется «(.+)»(?: \(([^()]*)\))?")
HABR_TAG = re.compile(r"[\w][\w ./+#-]{0,43}", re.UNICODE)
HABR_MONEY = re.compile(r"(?:(от|до)\s+)?(\d(?:[\d ]*\d)?)(?:\s*₽?\s*(?:до|[–—-])\s*(\d(?:[\d ]*\d)?))?\s*₽", re.I)
HABR_CITY = re.compile(r"([^().,]{1,100}) \(([^().,]{1,50})\)")

REGION_NAMES = {
    "город москва": "Москва",
    "г москва": "Москва",
    "город санкт петербург": "Санкт-Петербург",
    "г санкт петербург": "Санкт-Петербург",
    "город казань": "Казань",
    "г казань": "Казань",
}
FORMATS = {
    "удаленная работа": "Удалённо",
    "дистанционная работа": "Удалённо",
    "гибридный формат": "Гибрид",
    "работа в офисе": "Офис",
}


class FeedError(Exception):
    """The source failed or its response did not match the feed contract."""


def _text(value, maximum: int) -> str:
    return " ".join(value.split())[:maximum] if isinstance(value, str) else ""


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", text.casefold().replace("ё", "е")))


def _date(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).date().isoformat()
    except ValueError:
        return None


def _portal_url(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"https", "http"}
            and url.netloc in {"trudvsem.ru", "www.trudvsem.ru"}
            and url.path.startswith("/vacancy/card/")
        ):
            return urlunsplit(("https", "trudvsem.ru", url.path, "", ""))
    except ValueError:
        pass
    return None


def _amount(value) -> int | None:
    if type(value) is int and 0 < value <= 1_000_000_000:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,9}", value.strip()):
        return int(value) or None
    return None


def _salary(entry: dict) -> dict | None:
    low, high = _amount(entry.get("salary_min")), _amount(entry.get("salary_max"))
    if (not low and not high) or (low and high and low > high):
        return None
    currency = _text(entry.get("currency"), 20).strip('«»"').strip().casefold()
    if currency in {"rub", "rur", "руб", "руб.", "российский рубль"}:
        currency = "RUB"
    elif not re.fullmatch("[a-z]{3}", currency):
        currency = None
    else:
        currency = currency.upper()
    return {"min": low, "max": high, "currency": currency, "tax": None, "period": None}


def _role_id(title: str) -> str | None:
    words = f" {_words(title)} "
    roles = [
        role
        for role, terms in ROLE_TERMS.items()
        if any(f" {_words(term)} " in words for term in terms)
    ]
    return roles[0] if len(roles) == 1 else None


def _normalize(entry: dict, source: dict) -> dict | None:
    title = _text(entry.get("job-name"), 250)
    role_id = _role_id(title)
    if role_id is None:
        return None
    try:
        vacancy_id = f"trudvsem-{UUID(str(entry.get('id')))}"
    except ValueError:
        return None
    url = _portal_url(entry.get("vac_url"))
    if not url:
        return None
    company = entry.get("company")
    region = entry.get("region")
    employer = _text(company.get("name"), 200) if isinstance(company, dict) else ""
    region_name = _text(region.get("name"), 100) if isinstance(region, dict) else ""
    requirement = entry.get("requirement")
    requirement = requirement if isinstance(requirement, dict) else {}
    experience = requirement.get("experience")
    if type(experience) is int:
        experience = str(experience)
    experience = redact_contacts(_text(experience, 80))
    requirements = _join_description(
        entry.get("requirements"), entry.get("qualification"), requirement.get("qualification")
    )
    description = "\n\n".join(dict.fromkeys(filter(None, (_join_description(entry.get("duty")), requirements))))
    skills = entry.get("skills")
    tags = []
    if isinstance(skills, list):
        for item in skills:
            name = _text(item.get("name") if isinstance(item, dict) else item, 80)
            if name and HABR_TAG.fullmatch(name):
                tags.append(name)
    level = next((LEVEL_TAGS[word] for word in _words(title).split() if word in LEVEL_TAGS), None)
    return {
        "id": vacancy_id,
        "roleId": role_id,
        "title": title,
        "company": employer,
        "region": REGION_NAMES.get(_words(region_name), region_name),
        "format": FORMATS.get(_words(_text(entry.get("schedule"), 80))),
        "level": level,
        "mode": "live",
        "source": SOURCE,
        "snapshotVersion": source["version"],
        "url": url,
        "published": _date(entry.get("creation-date")),
        "fetched": source["date"],
        "status": "active",
        "salary": _salary(entry),
        "requirements": [],
        **({"listedSkills": list(dict.fromkeys(tags))} if tags else {}),
        **({"description": description} if description else {}),
        **({"sourceRequirementText": requirements} if requirements else {}),
        **({"sourceExperience": experience} if experience else {}),
    }


def _join_description(*values: object) -> str:
    parts = (
        redact_contacts(plain_description(value))
        for value in values if isinstance(value, str) and value.strip()
    )
    return "\n\n".join(dict.fromkeys(part for part in parts if part))


def _enrich_local(job: dict, matcher: SkillMentions) -> None:
    body = job.get("description", "")
    experience = job.get("sourceExperience", "")
    if body or experience:
        job.update(listing_evidence(
            body,
            matcher,
            job.get("listedSkills", []),
            requirements=job.get("sourceRequirementText", ""),
            structured_experience=experience,
        ))


def _fetch_page(term: str, offset: int) -> list[dict]:
    params = {"text": term, "limit": PAGE_SIZE}
    if offset:
        params["offset"] = offset
    query = urlencode(params)
    request = Request(f"{API_URL}?{query}", headers={"User-Agent": "SalarySense/0.1"})
    try:
        with urlopen(request, timeout=18) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise FeedError("Ответ источника превысил допустимый размер.")
        payload = json.loads(body)
        if str(payload["status"]) != "200":
            raise FeedError("Источник вернул ошибку в ответе API.")
        results = payload.get("results") or {}
        rows = results.get("vacancies", [])
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise FeedError("Получена неверная страница вакансий.")
        if any(not isinstance(row["vacancy"], dict) for row in rows):
            raise FeedError("Получена неверная запись вакансии.")
        return [row["vacancy"] for row in rows]
    except OSError as error:
        raise FeedError(f"API «Работа России» недоступен ({error}).") from error
    except (ValueError, KeyError, TypeError) as error:
        raise FeedError("Неверный формат ответа API «Работа России».") from error


def _snapshot_source(name: str, url: str, prefix: str) -> dict:
    now = datetime.now(UTC)
    return {
        "source": name,
        "url": url,
        "mode": "live",
        "version": f"{prefix}-{now:%Y%m%dT%H%M%S%fZ}",
        "date": now.date().isoformat(),
    }


def _trudvsem_search(term: str, pages: int) -> list[dict]:
    result = []
    for offset in range(pages):
        entries = _fetch_page(term, offset)
        result.extend(entries)
        if len(entries) < PAGE_SIZE:
            break
    return result


def refresh(path: Path, pages: int) -> int:
    source = _snapshot_source(SOURCE, SOURCE_URL, "trudvsem")
    jobs = {}
    terms = tuple(dict.fromkeys(term for names in ROLE_TERMS.values() for term in names[:3]))
    failures = {}
    with ThreadPoolExecutor(max_workers=3) as workers:
        pending = {term: workers.submit(_trudvsem_search, term, pages) for term in terms}
        for term, task in pending.items():
            try:
                entries = task.result()
            except FeedError as error:
                failures[term] = error
                print(f"{term}: {error}", file=sys.stderr)
                continue
            for entry in entries:
                if job := _normalize(entry, source):
                    jobs.setdefault(job["id"], job)
    if failures:
        if not jobs:
            raise next(iter(failures.values()))
        source["failedQueries"] = list(failures)
    matcher = SkillMentions(
        skill for job in jobs.values() for skill in job.get("listedSkills", [])
    )
    for job in jobs.values():
        _enrich_local(job, matcher)
    return _update_source(path, source, jobs)


def _habr_salary(raw: str) -> dict | None:
    if not (match := HABR_MONEY.fullmatch(" ".join(raw.split()))):
        return None
    direction, amount, upper = match.groups()
    direction = direction.casefold() if direction else None
    number = _amount(amount.replace(" ", ""))
    if number is None:
        return None
    minimum = number if direction != "до" else None
    maximum = _amount(upper.replace(" ", "")) if upper else number if direction != "от" else None
    if (upper and (maximum is None or maximum < number)) or (upper and direction == "до"):
        return None
    return {"min": minimum, "max": maximum, "currency": "RUB", "tax": None, "period": None}


def _habr_skills(description: str) -> tuple[str | None, list[str]]:
    before, marker, raw = description.rpartition("Требуемые навыки: ")
    if not marker or not before:
        return None, []
    tags = (tag.strip().removeprefix("#") for tag in raw.rstrip(".").split(","))
    level = None
    skills = {}
    for tag in tags:
        if key := LEVEL_TAGS.get(tag.casefold()):
            level = key if level is None else level
        elif HABR_TAG.fullmatch(tag):
            skills.setdefault(tag.casefold(), tag)
    return level, list(skills.values())[:40]


def _normalize_habr(item: ElementTree.Element, source: dict, published_role: str | None = None) -> dict | None:
    title_with_details = item.findtext("title", "")
    if not (title_match := HABR_TITLE.fullmatch(title_with_details)):
        return None
    title, details = title_match.groups()
    role_id = _role_id(title) or published_role
    if not role_id:
        return None
    ref = item.findtext("guid", "")
    url = f"{HABR_URL}vacancies/{ref}"
    if not re.fullmatch(r"[0-9]{1,15}", ref) or item.findtext("link") != url:
        return None
    pay = _text(details, 250).rsplit(", ", 1)[-1]
    description = _text(item.findtext("description"), 3000)
    _, separator, facts = description.partition(f"на вакансию «{title}». ")
    location, _, conditions = facts.partition(". ")
    cities = HABR_CITY.findall(location) if separator else []
    regions = list(dict.fromkeys(city.strip() for city, country in cities if country == "Россия"))
    if not regions:
        return None
    try:
        published = parsedate_to_datetime(item.findtext("pubDate", "")).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return None
    level, skills = _habr_skills(facts)
    return {
        "id": f"habr-{ref}",
        "roleId": role_id,
        "title": title,
        "company": _text(item.findtext("author"), 200),
        "region": regions[0],
        **({"regions": regions} if len(regions) > 1 else {}),
        "format": "Удалённо" if "Можно удалённо." in facts else None,
        "level": level,
        "mode": "live",
        "source": HABR_SOURCE,
        "snapshotVersion": source["version"],
        "url": url,
        "published": published,
        "fetched": source["date"],
        "status": "active",
        "salary": _habr_salary(pay) or _habr_salary(conditions.partition(". ")[0]),
        "requirements": [],
        "listedSkills": skills,
    }


def _fetch_habr(term: str, page: int | None = None, specialty: int | None = None) -> list[ElementTree.Element]:
    params = {"q": term} if term else {}
    if page is not None:
        params.update({"page": str(page), "per_page": "25"})
    if specialty is not None:
        params.update({"s[]": str(specialty), "specs_ids[]": str(specialty)})
    address = HABR_RSS + ("?" + urlencode(params) if params else "")
    request = Request(address, headers={"User-Agent": "SalarySense/0.1 (local RSS reader)"})
    try:
        try:
            response = urlopen(request, timeout=8)
        except HTTPError:
            raise
        except (URLError, TimeoutError):
            time.sleep(0.75)
            response = urlopen(request, timeout=8)
        with response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES or b"<!DOCTYPE" in raw.upper():
            raise FeedError("Неподдерживаемый размер или тип RSS-ответа.")
        channel = ElementTree.fromstring(raw).find("channel")
        if channel is None:
            raise FeedError("В ответе Хабр Карьеры отсутствует RSS-канал.")
        return channel.findall("item")
    except (OSError, ElementTree.ParseError) as error:
        raise FeedError(
            f"Не удалось прочитать RSS Хабр Карьеры для запроса {term!r}: {error}."
        ) from error


def enrich_habr_jobs(jobs: dict, limit: int) -> int:
    if not limit:
        return 0
    mentions = SkillMentions(label for job in jobs.values() for label in job.get("listedSkills", []))
    groups: dict[str, list] = {}
    for job in jobs.values():
        if job.get("listingEvidenceVersion") != EVIDENCE_VERSION:
            groups.setdefault(job["roleId"], []).append(job)
    queue = [job for group in zip_longest(*groups.values()) for job in group if job][:limit]

    def enrich(job: dict) -> bool:
        try:
            body = fetch_description(job["url"])
        except DescriptionUnavailable:
            return False
        job.update(listing_evidence(body, mentions, job.get("listedSkills", [])))
        return True

    with ThreadPoolExecutor(max_workers=3) as workers:
        return len(queue) - sum(workers.map(enrich, queue))


def refresh_habr(path: Path, detail_limit: int = 0, pages: int = 1, query_pages: int = 1) -> int:
    source = _snapshot_source(HABR_SOURCE, HABR_URL, "habr")
    jobs = {}
    failures = []
    for term in HABR_QUERIES:
        try:
            items = _fetch_habr(term)
        except FeedError as error:
            failures.append(term or "все вакансии")
            print(error, file=sys.stderr)
            continue
        for item in items:
            if job := _normalize_habr(item, source):
                jobs.setdefault(job["id"], job)
        time.sleep(0.25)
    with ThreadPoolExecutor(max_workers=4) as workers:
        sections = [
            ("", page, specialty)
            for specialty in HABR_SPECIALTIES for page in range(1, min(pages, 3) + 1)
        ]
        sections.extend(("", page, None) for page in range(2, pages + 1))
        sections.extend((term, page, None) for term in HABR_QUERIES if term for page in range(2, query_pages + 1))
        requests = {
            (term, page, specialty): workers.submit(_fetch_habr, term, page, specialty)
            for term, page, specialty in sections
        }
        for (term, page, specialty), task in requests.items():
            try:
                for item in task.result():
                    if job := _normalize_habr(item, source, HABR_SPECIALTIES.get(specialty)):
                        jobs.setdefault(job["id"], job)
            except FeedError as error:
                location = term or (f"специализация {specialty}" if specialty else "все вакансии")
                label = f"{location}, страница {page}"
                failures.append(label)
                print(f"{label}: {error}", file=sys.stderr)
    if failures and jobs:
        source["failedQueries"] = failures
    old_source, old_jobs = load_snapshot(path)
    if old_source and old_source["date"] == source["date"]:
        for job in jobs.values():
            old = old_jobs.get(job["id"], {})
            if old.get("published") == job["published"]:
                for field in (
                    "descriptionSkills", "requirementSkills", "requirementText",
                    "experience", "listingEvidenceVersion",
                ):
                    if field in old:
                        job[field] = old[field]
    if failures := enrich_habr_jobs(jobs, detail_limit):
        source["failedDetails"] = failures
    return _update_source(path, source, jobs)


def enrich_snapshot(path: Path, detail_limit: int, selected: tuple[str, ...]) -> int:
    source, jobs = load_snapshot(path)
    if not source or not jobs:
        raise FeedError("Не найден локальный снимок вакансий для повторного извлечения.")
    if "trudvsem" in selected:
        matcher = SkillMentions(
            label for job in jobs.values() for label in job.get("listedSkills", [])
        )
        for job in jobs.values():
            if job["source"] == SOURCE:
                _enrich_local(job, matcher)
    if "habr" in selected and detail_limit:
        habr = {identifier: job for identifier, job in jobs.items() if job["source"] == HABR_SOURCE}
        failures = enrich_habr_jobs(habr, detail_limit)
        if failures:
            print(f"Хабр Карьера: недоступно оригиналов вакансий: {failures}.", file=sys.stderr)
    return _save_snapshot(path, source, jobs)


def _update_source(path: Path, source: dict, jobs: dict) -> int:
    if not jobs:
        raise FeedError("Источник не вернул вакансий, которые удалось сопоставить с ИТ-ролями.")
    previous, saved = load_snapshot(path)
    if not previous:
        return _save_snapshot(path, source, jobs)
    retained = {
        identifier: job for identifier, job in saved.items()
        if job["source"] != source["source"]
        or (source.get("failedQueries") and not job_is_stale(job))
    }
    providers = {
        item["source"]: item for item in previous.get("providers", [previous])
        if item["source"] != source["source"]
    }
    providers[source["source"]] = source
    if len(providers) == 1:
        return _save_snapshot(path, source, retained | jobs)
    combined = _snapshot_source("Российские вакансии", "", "market")
    combined["providers"] = list(providers.values())
    return _save_snapshot(path, combined, retained | jobs)


def _save_snapshot(path: Path, source: dict, jobs: dict) -> int:
    if not jobs:
        raise FeedError("Источник не вернул вакансий, которые удалось сопоставить с ИТ-ролями.")
    source["from"] = min(
        (job["published"] for job in jobs.values() if job["published"]), default=None
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(
                {"schema": SCHEMA, "source": source, "jobs": list(jobs.values())},
                handle,
                ensure_ascii=False,
            )
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return len(jobs)


def load_snapshot(path: Path) -> tuple[dict | None, dict[str, dict]]:
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        if snapshot["schema"] != SCHEMA:
            raise ValueError("unsupported snapshot schema")
        source = snapshot["source"]
        date.fromisoformat(source["date"])
        return source, {job["id"]: job for job in snapshot["jobs"]}
    except FileNotFoundError:
        return None, {}
    except (OSError, ValueError, TypeError, KeyError):
        logging.getLogger(__name__).warning("Не удалось прочитать снимок вакансий: %s", path)
        return None, {}


def is_stale(source: dict) -> bool:
    if "providers" in source:
        return all(is_stale(provider) for provider in source["providers"])
    return datetime.now(UTC).date() - date.fromisoformat(source["date"]) >= STALE_AFTER


def job_is_stale(job: dict) -> bool:
    return is_stale({"date": job["fetched"]})


def main() -> int:
    from .career_feed import EMPLOYERS, refresh_company

    parser = argparse.ArgumentParser(description="Обновить локальный снимок реальных вакансий")
    parser.add_argument("--source", choices=("all", "habr", "trudvsem", *EMPLOYERS), default="all")
    parser.add_argument(
        "--detail-limit", type=int, default=150, metavar="0..200",
        help="сколько оригиналов Хабр Карьеры проверить на навыки, требования и опыт",
    )
    parser.add_argument(
        "--enrich-cached", action="store_true",
        help="повторно извлечь сведения для записей снимка без обновления дат и поисковых запросов",
    )
    parser.add_argument(
        "--pages",
        type=int,
        choices=range(1, 4),
        default=1,
        help="максимум страниц на один поисковый запрос (по умолчанию 1)",
    )
    parser.add_argument("--habr-pages", type=int, default=20, metavar="1..40",
                        help="страницы общего RSS-каталога Хабр Карьеры")
    parser.add_argument("--habr-query-pages", type=int, default=3, choices=range(1, 7),
                        help="страницы RSS для каждого поискового запроса Хабр Карьеры")
    args = parser.parse_args()
    if not 0 <= args.detail_limit <= 200:
        parser.error("--detail-limit: допустимы значения от 0 до 200")
    if not 1 <= args.habr_pages <= 40:
        parser.error("--habr-pages: допустимы значения от 1 до 40")
    path = Settings.from_env().vacancy_snapshot_path
    refreshers = {
        "habr": (refresh_habr, (path, args.detail_limit, args.habr_pages, args.habr_query_pages)),
        "trudvsem": (refresh, (path, args.pages)),
        **{prefix: (refresh_company, (path, prefix)) for prefix in EMPLOYERS},
    }
    selected = tuple(refreshers) if args.source == "all" else (args.source,)
    if args.enrich_cached:
        if args.source in EMPLOYERS:
            parser.error("--enrich-cached поддерживает Хабр Карьеру и «Работу России».")
        try:
            count = enrich_snapshot(path, args.detail_limit, selected)
        except (FeedError, OSError) as error:
            print(error, file=sys.stderr)
            return 1
        print(f"Вакансий в снимке: {count}. Файл: {path}")
        return 0
    count = None
    for identifier in selected:
        load, arguments = refreshers[identifier]
        try:
            count = load(*arguments)
        except (FeedError, OSError) as error:
            print(f"{identifier}: {error}", file=sys.stderr)
    if count is None:
        return 1
    print(f"Вакансий в снимке: {count}. Файл: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
