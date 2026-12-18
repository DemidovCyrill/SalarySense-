"""Import public vacancy facts from the employers' career pages."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

from . import vacancy_feed as feed
from .vacancy_description import SkillMentions, plain_description
from .vacancy_evidence import listing_evidence

YANDEX = "https://yandex.ru"
SELECTEL = "https://selectel.ru"
EMPLOYERS = {"yandex": ("Яндекс", YANDEX), "selectel": ("Selectel", SELECTEL)}
YANDEX_LIST = f"{YANDEX}/jobs/vacancies"
SELECTEL_LIST = f"{SELECTEL}/careers/all/"
SELECTEL_REGIONS = {"Москва", "Санкт-Петербург", "Новосибирск", "Казань", "Екатеринбург", "Нижний Новгород", "Самара", "Краснодар", "Владивосток"}
YANDEX_QUERIES = (
    "тестирование", "инженер по тестированию", "стажёр тестирование", "QA", "Python", "Java", "Go",
    "бэкенд", "фронтенд", "iOS", "Android", "DevOps", "ML", "безопасность", "аналитик данных",
    "дизайнер", "менеджер продукта", "технический руководитель",
)
PATHS = {
    "yandex": re.compile(r"/jobs/vacancies/[\w-]+-(\d{2,12})/?"),
    "selectel": re.compile(r"/careers/all/vacancy/(\d{1,12})/?"),
}
UA = "SalarySense/0.1 (local vacancy reader)"


class Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:
        href = dict(attrs).get("href")
        if tag == "a" and href:
            self.urls.append(href)


def listing_links(html: str, prefix: str) -> list[str]:
    _, host = EMPLOYERS[prefix]
    parser = Links()
    parser.feed(html)
    found = {}
    for href in parser.urls:
        url = urlsplit(urljoin(host, href))
        if f"{url.scheme}://{url.netloc}" == host and (identifier := PATHS[prefix].fullmatch(url.path)):
            found.setdefault(identifier[1], host + url.path)
    return list(found.values())


def _read(url: str) -> str:
    try:
        with urlopen(Request(url, headers={"User-Agent": UA}), timeout=8) as response:
            if urlsplit(response.geturl()).netloc != urlsplit(url).netloc:
                raise feed.FeedError("Неожиданный переход на другую площадку.")
            data = response.read(3_000_001)
    except OSError as error:
        raise feed.FeedError(f"Не удалось прочитать {url}: {error}") from error
    if len(data) > 3_000_000:
        raise feed.FeedError("Страница вакансии слишком велика.")
    return data.decode("utf-8", errors="replace")


def _structured_postings(html: str):
    for block in re.findall(r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            entry = json.loads(block)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("@type") == "JobPosting":
            yield entry


def _yandex_data(html: str, identifier: str) -> dict | None:
    entry = next(_structured_postings(html), None)
    metadata = entry.get("identifier") if entry else None
    if not isinstance(metadata, dict) or str(metadata.get("value")) != identifier:
        return None
    if (expires := feed._date(entry.get("validThrough"))) and expires < datetime.now(UTC).date().isoformat():
        return None
    locations = entry.get("jobLocation") or []
    if isinstance(locations, dict):
        locations = [locations]
    places = [location.get("address") or {} for location in locations if isinstance(location, dict)]
    cities = [address.get("addressLocality") for address in places
              if isinstance(address, dict) and address.get("addressCountry") in ("RU", "Россия")]
    amount = entry.get("baseSalary") or {}
    salary = None
    if isinstance(amount, dict) and amount.get("currency") == "RUB" and isinstance(value := amount.get("value"), dict):
        low = feed._amount(value.get("minValue") or value.get("value"))
        high = feed._amount(value.get("maxValue") or value.get("value"))
        if (low or high) and not (low and high and low > high):
            period = {"MONTH": "month", "YEAR": "year", "WEEK": "week", "DAY": "day", "HOUR": "hour"}.get(value.get("unitText"))
            salary = {"currency": "RUB", "period": period,
                      "tax": None, "min": low, "max": high}
    return {
        "title": entry.get("title"), "cities": cities, "date": feed._date(entry.get("datePosted")),
        "body": entry.get("description"), "qualifications": entry.get("qualifications"), "salary": salary,
        "format": "Удалённо" if entry.get("jobLocationType") == "TELECOMMUTE" else None,
    }


def _selectel_data(html: str, identifier: str) -> dict | None:
    match = re.search(r'<script\b[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not match:
        return None
    try:
        values = json.loads(match[1])
        def value(index):
            return values[index] if type(index) is int and 0 <= index < len(values) else None

        entry = next((node for node in values if isinstance(node, dict) and "detailed_desc" in node
                      and str(value(node.get("id"))) == identifier), None)
        if not entry:
            return None
        cities = [value(value(index).get("name")) for index in value(entry.get("cities")) or [] if isinstance(value(index), dict)]
        cities = [city for city in cities if isinstance(city, str) and city in SELECTEL_REGIONS]
        tag = value(entry.get("tag")) or {}
        return {
            "title": value(entry.get("title")), "cities": cities, "date": feed._date(value(entry.get("published_at"))),
            "body": value(entry.get("detailed_desc")), "role": "security" if value(tag.get("name")) == "sec" else None,
            "format": "Удалённо" if value(entry.get("is_remote_available")) is True else None,
        }
    except (ValueError, TypeError, AttributeError):
        return None


def normalize_company_posting(html: str, url: str, prefix: str, source: dict, mentions: SkillMentions) -> dict | None:
    match = PATHS[prefix].fullmatch(urlsplit(url).path)
    if not match:
        return None
    data = (_yandex_data if prefix == "yandex" else _selectel_data)(html, match[1])
    if not data:
        return None
    title = feed._text(data.get("title"), 250)
    role = feed._role_id(title) or data.get("role")
    cities = list(dict.fromkeys(city.strip() for city in data.get("cities", []) if isinstance(city, str) and city.strip()))
    if not role or not cities:
        return None
    body = plain_description(data.get("body") or "")
    qualifications = plain_description(data.get("qualifications") or "")
    evidence = listing_evidence(body, mentions, [], requirements=qualifications)
    # Keep extracted facts alongside the original link rather than storing the full advertisement.
    evidence.pop("requirementText", None)
    evidence["experience"].pop("evidence", None)
    return {
        "id": f"{prefix}-{match[1]}", "title": title, "company": EMPLOYERS[prefix][0], "roleId": role,
        "region": cities[0], "regions": cities, "format": data.get("format"), "level": None,
        "mode": "live", "status": "active", "source": source["source"], "snapshotVersion": source["version"],
        "url": url, "published": data.get("date"), "fetched": source["date"], "salary": data.get("salary"),
        "requirements": [], "listedSkills": [], **evidence,
    }


def refresh_company(path: Path, prefix: str) -> int:
    name, host = EMPLOYERS[prefix]
    robots = RobotFileParser()
    robots.parse(_read(host + "/robots.txt").splitlines())
    pages = [SELECTEL_LIST] if prefix == "selectel" else [
        YANDEX_LIST, f"{YANDEX}/jobs/professions/tester",
        *(f"{YANDEX_LIST}?{urlencode({'text':term})}" for term in YANDEX_QUERIES),
    ]
    source = feed._snapshot_source(name, pages[0], prefix)
    _, old = feed.load_snapshot(path)
    mentions = SkillMentions(label for job in old.values() for label in job.get("listedSkills", []))
    failed = []

    def load(url: str) -> str | None:
        if not robots.can_fetch(UA, url):
            return None
        try:
            return _read(url)
        except feed.FeedError:
            return None

    with ThreadPoolExecutor(max_workers=3) as executor:
        links = {}
        for url, page in zip(pages, executor.map(load, pages), strict=True):
            if page is None:
                failed.append(url)
            else:
                links.update(dict.fromkeys(listing_links(page, prefix)))
        jobs = {}
        selected = list(links)[:120]
        for url, page in zip(selected, executor.map(load, selected), strict=True):
            if page is None:
                failed.append(url)
            elif job := normalize_company_posting(page, url, prefix, source, mentions):
                jobs[job["id"]] = job
    if not jobs:
        raise feed.FeedError(f"{name} не вернул вакансий с российским городом и подходящей ролью.")
    if failed:
        source["failedQueries"] = failed
    return feed._update_source(path, source, jobs)
