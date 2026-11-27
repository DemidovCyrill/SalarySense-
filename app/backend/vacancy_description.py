"""Read a public Habr JobPosting and find literal skill names in its text."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Iterable
from functools import lru_cache
from html.parser import HTMLParser
from urllib.request import Request, urlopen

from . import catalog
from .market_skills import display_label, key, skill_id

_VACANCY_URL = re.compile(r"https://career\.habr\.com/vacancies/[0-9]+")
_SCHEMA = re.compile(
    r"""<script\b[^>]*\btype=["']application/ld\+json["'][^>]*>(.*?)</script\s*>""",
    re.IGNORECASE | re.DOTALL,
)
_BLOCKS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "section"}
_HIDDEN = {"script", "style", "template"}
_MAX_PAGE = 1_500_000


class DescriptionUnavailable(Exception):
    """The original posting does not provide readable description data."""


class _DescriptionText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = None

    def handle_starttag(self, tag, attrs) -> None:
        if tag in _HIDDEN:
            self.hidden = tag
        elif self.hidden is None and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag) -> None:
        if tag == self.hidden:
            self.hidden = None
        elif self.hidden is None and tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data) -> None:
        if self.hidden is None:
            self.parts.append(data)


def parse_description(page: str) -> str | None:
    for block in _SCHEMA.findall(page):
        try:
            posting = json.loads(block)
        except ValueError:
            continue
        if not isinstance(posting, dict) or posting.get("@type") != "JobPosting":
            continue
        body = posting.get("description")
        if not isinstance(body, str) or not body.strip():
            continue
        return plain_description(body) or None
    return None


def plain_description(body: str) -> str:
    parser = _DescriptionText()
    parser.feed(body)
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n\n".join(line for line in lines if line)


@lru_cache(maxsize=256)
def _fetch(url: str, hour: int) -> str:
    request = Request(url, headers={"User-Agent": "SalarySense/0.1 (local vacancy reader)"})
    try:
        with urlopen(request, timeout=7) as response:
            if response.geturl() != url:
                raise DescriptionUnavailable
            data = response.read(_MAX_PAGE + 1)
    except OSError as error:
        raise DescriptionUnavailable from error
    if len(data) <= _MAX_PAGE and (
        description := parse_description(data.decode("utf-8", errors="replace"))
    ):
        return description
    raise DescriptionUnavailable


def fetch_description(url: str) -> str:
    if not _VACANCY_URL.fullmatch(url):
        raise DescriptionUnavailable
    return _fetch(url, int(time.time()) // 3600)


class SkillMentions:
    def __init__(self, labels: Iterable[str]) -> None:
        names = {key(label): display_label(label) for label in labels}
        names.update({key(item["name"]): item["name"] for item in catalog.SKILLS.values()})
        common = (
            "PostgreSQL",
            "React.js",
            "HTML",
            "CSS",
            "HTTP",
            "REST",
            "TypeScript",
            "Kubernetes",
            "Redis",
            "Apache Kafka",
            "Playwright",
            "Selenium",
            "MySQL",
            "MongoDB",
            "Django",
            "FastAPI",
            "Node.js",
            "Spring Boot",
            "GitLab CI",
            "Jenkins",
            "Terraform",
            "Ansible",
            "Prometheus",
            "Grafana",
            "Figma",
        )
        names.update({key(label): label for label in common})
        self.names = {label: value for label, value in names.items() if len(label) >= 3}
        self.pattern = re.compile(
            r"(?<!\w)("
            + "|".join(map(re.escape, sorted(self.names, key=len, reverse=True)))
            + r")(?!\w)"
        )

    def find(self, description: str, existing: Iterable[str] = ()) -> list[str]:
        seen = {skill_id(label) for label in existing}
        found = []
        for match in self.pattern.finditer(key(description)):
            name = self.names[match[0]]
            identifier = skill_id(name)
            if identifier not in seen:
                seen.add(identifier)
                found.append(name)
        return found[:30]
