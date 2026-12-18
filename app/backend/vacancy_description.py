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
_BLOCKS = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "section", "tr"}
_HIDDEN = {"script", "style", "template"}
_MAX_PAGE = 1_500_000
_CONTACTS = (
    re.compile(r"[\w.+-]+@[\w.-]+\.[a-zа-я]{2,}", re.I),
    re.compile(r"(?<!\d)(?:(?:\+7|8)[ \t().-]*)?(?:[ \t().-]*\d){10}(?!\d)"),
    re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/[\w+/.-]+|(?<!\w)@[\w_]{3,}", re.I),
    re.compile(
        r"^\s*(?:контактное лицо|имя контактного лица|ответственный за вакансию)\s*[:–—-].*$",
        re.I | re.M,
    ),
)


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


def redact_contacts(text: str) -> str:
    for pattern in _CONTACTS:
        text = pattern.sub("[контакт скрыт]", text)
    return text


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
        return redact_contacts(description)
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
            "PostgreSQL", "MySQL", "Oracle", "SQLite", "Microsoft SQL Server", "Redis",
            "MongoDB", "ClickHouse", "Elasticsearch", "OpenSearch", "Apache Kafka",
            "RabbitMQ", "gRPC", "GraphQL", "WebSocket", "OpenAPI", "HTTP", "REST",
            "Golang", "C++", "C#", "PHP", "Rust", "Kotlin", "Scala", "Ruby",
            ".NET", "ASP.NET Core", "Django", "FastAPI", "Flask", "Spring Boot",
            "Spring Framework", "Hibernate", "Maven", "Gradle", "Laravel", "Symfony",
            "Node.js", "NestJS", "Express.js", "Vue.js", "Nuxt", "Next.js",
            "React.js", "Redux", "Angular", "Svelte", "Vite", "Webpack", "HTML", "CSS",
            "Sass", "Tailwind CSS", "TypeScript", "Storybook", "React Testing Library",
            "Swift", "SwiftUI", "UIKit", "Xcode", "Android SDK", "Android Studio",
            "Jetpack Compose", "Flutter", "Dart", "React Native", "Kotlin Multiplatform",
            "Playwright", "Selenium", "Cypress", "Jest", "JUnit", "pytest", "Postman",
            "Appium", "Allure", "JMeter", "Charles Proxy", "TestRail", "Mocking",
            "Kubernetes", "Helm", "Istio", "OpenShift", "Argo CD", "GitLab CI", "Jenkins",
            "GitHub Actions", "Terraform", "Ansible", "Pulumi", "Prometheus", "Grafana",
            "OpenTelemetry", "Loki", "Zabbix", "Nginx", "Bash", "PowerShell",
            "AWS", "Azure", "Google Cloud", "Yandex Cloud", "Vault",
            "OWASP", "SOC", "SIEM", "DLP", "WAF", "Kali Linux", "Burp Suite",
            "MITRE ATT&CK", "Wireshark", "ISO 27001", "Пентест", "Аудит безопасности",
            "pandas", "NumPy", "scikit-learn", "PyTorch", "TensorFlow", "CatBoost",
            "Hugging Face", "MLOps", "MLflow", "LLM", "NLP", "RAG", "Spark",
            "Apache Airflow", "Tableau", "Power BI", "DataLens", "dbt", "Excel",
            "A/B-тестирование", "Анализ данных", "Математическая статистика",
            "Figma", "FigJam", "Adobe Photoshop", "Продуктовая аналитика",
            "Пользовательские исследования", "Юнит-экономика", "Продуктовые метрики",
            "Управление продуктом", "Управление проектами", "Scrum", "Kanban",
            "Jira", "Confluence", "BPMN", "UML", "Системный анализ",
        )
        names.update({key(label): label for label in common})
        aliases = {
            "argocd": "Argo CD", "k8s": "Kubernetes", "k8": "Kubernetes",
            "kafka": "Apache Kafka", "ms sql": "Microsoft SQL Server",
            "mssql": "Microsoft SQL Server", "postgres": "PostgreSQL",
            "reactjs": "React.js", "nodejs": "Node.js", "vuejs": "Vue.js",
            "vue": "Vue.js", "powerbi": "Power BI", "a/b тестирование": "A/B-тестирование",
            "автоматизация тестирования": "Автоматизация тестирования",
            "автоматизации тестирования": "Автоматизация тестирования",
            "ручное тестирование": "Ручное тестирование", "ручного тестирования": "Ручное тестирование",
            "функциональное тестирование": "Функциональное тестирование",
            "функционального тестирования": "Функциональное тестирование",
            "регрессионное тестирование": "Регрессионное тестирование",
            "регрессионного тестирования": "Регрессионное тестирование",
            "тестирование веб-интерфейсов": "Тестирование веб-интерфейсов",
            "тестирования веб-интерфейсов": "Тестирование веб-интерфейсов", "дизайн-система": "Дизайн-системы",
        }
        names.update(aliases)
        self.names = {
            label: value for label, value in names.items() if len(label) >= 3 or label == "c#"
        }
        self.pattern = re.compile(
            r"(?<!\w)("
            + "|".join(map(re.escape, sorted(self.names, key=lambda label: (-len(label), label))))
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
        return found
