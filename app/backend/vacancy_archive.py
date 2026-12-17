"""Read-only retrieval of historical Russian IT vacancies, scoped separately from live jobs."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from . import catalog, knowledge_market
from .market_skills import key, skill_id
from .rag.answer import RagService
from .rag.bm25 import Document, Hit
from .rag.llm import LlmUnavailable
from .rag.text import query_terms

DATASET = "https://huggingface.co/datasets/alekseevpavel04/ru-it-vacancies"
REVISION = "c522c3654cdf9dbef49b8095bc5344447dc3234f"
ATTRIBUTION = "Портал «Работа в России», trudvsem.ru, открытые данные Роструда"

ROLE_GROUPS = {
    "analyst": ("business_analyst", "data_analyst", "system_analyst"),
    "ml": ("ml_engineer", "data_scientist", "mlops"),
    "pm": ("manager",),
    "lead": ("software_engineer", "backend", "frontend", "fullstack", "mobile"),
}
ARCHIVE_ROLES = {
    "системный администратор": "sysadmin", "системного администратора": "sysadmin",
    "техподдержка": "support", "техподдержки": "support", "1с": "developer_1c",
    "фулстек": "fullstack", "fullstack": "fullstack", "data engineer": "data_engineer",
    "data analyst": "data_analyst", "системный аналитик": "system_analyst",
    "бизнес-аналитик": "business_analyst", "embedded": "embedded",
}
_ARCHIVE = re.compile(r"\b(?:архив\w*|историческ\w*|работ[аеуы]\s+россии|trudvsem)\b")
_FREQUENCY = re.compile(r"\b(?:част\w*|чаще|популяр\w*|востребован\w*|дол[яюи]|топ)\b")
_REQUIRED = re.compile(r"\b(?:со?\s+|навыком\s+)([^,?.!]+)")
_LIST_SKILLS = re.compile(r"\b(?:навык\w*|технологи\w*|инструмент\w*)\b")

SCHEMA = """
CREATE TABLE metadata (name TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE vacancies (
    id TEXT NOT NULL UNIQUE, role TEXT NOT NULL, grade TEXT, published TEXT NOT NULL,
    title TEXT NOT NULL, employer TEXT, region TEXT, format TEXT, url TEXT,
    minimum REAL, maximum REAL, salary TEXT
);
CREATE INDEX vacancies_scope ON vacancies(role, grade, published);
CREATE TABLE skills (
    vacancy INTEGER NOT NULL, skill TEXT NOT NULL, label TEXT NOT NULL,
    PRIMARY KEY(vacancy, skill)
) WITHOUT ROWID;
CREATE INDEX skills_lookup ON skills(skill, vacancy);
CREATE VIRTUAL TABLE vacancy_terms USING fts5(terms, content='');
"""


def archive_url(url: str | None) -> str:
    parts = urlsplit(url or "")
    return url if parts.scheme == "https" and parts.netloc == "trudvsem.ru" else f"{DATASET}/tree/{REVISION}/data/trudvsem"


class VacancyArchive:
    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def requested(question: str) -> bool:
        return bool(_ARCHIVE.search(question))

    def answer(self, question: str, profile_role: str | None, rag: RagService, history: list[dict]) -> dict:
        if not self.path.is_file():
            return knowledge_market.answer("Архив вакансий ещё не загружен на сервер.", answerMode="data")
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            return self._answer(db, question, profile_role, rag, history)

    def _answer(self, db: sqlite3.Connection, question: str, profile_role: str | None, rag: RagService, history: list[dict]) -> dict:
        normalized = key(question)
        all_roles = re.search(r"\b(?:все\s+роли|всем\s+ролям|всех\s+ролей|всем\s+вакансиям|во\s+всем\s+архиве)\b", normalized)
        role = knowledge_market.role_for(normalized, None if all_roles else profile_role)
        explicit_role = next((value for name, value in ARCHIVE_ROLES.items() if knowledge_market._contains(normalized, name)), None)
        scope, params = ["1=1"], []
        labels = []
        roles = (explicit_role,) if explicit_role else ROLE_GROUPS.get(role, (role,)) if role else ()
        if roles:
            scope.append(f"v.role IN ({','.join('?' for _ in roles)})")
            params.extend(roles)
            labels.append(explicit_role.replace("_", " ") if explicit_role else catalog.get_role(role)["name"])
        grade = next((grade for grade, names in knowledge_market.LEVEL_NAMES.items()
                      if any(knowledge_market._contains(normalized, name) for name in names)), None)
        if role == "lead" and not explicit_role:
            grade = "lead"
        if grade:
            scope.append("v.grade = ?")
            params.append(grade)
            labels.append(grade.title())
        if years := sorted(set(re.findall(r"\b20\d{2}\b", normalized))):
            scope.append(f"substr(v.published,1,4) IN ({','.join('?' for _ in years)})")
            params.extend(years)
            labels.append(" и ".join(years))
        condition = " AND ".join(scope)
        meta = dict(db.execute("SELECT name, value FROM metadata"))
        archive_source = {
            "id": "AV-archive", "title": ATTRIBUTION, "url": archive_url(None), "version": meta["revision"],
        }
        title = " · ".join(["Архив вакансий", *labels])
        count = db.execute(f"SELECT count(*) FROM vacancies v WHERE {condition}", params).fetchone()[0]
        if not count:
            return knowledge_market.answer(f"{title}. По этим условиям записей нет. [AV-archive]",
                                           [archive_source], answerMode="data")

        if _FREQUENCY.search(normalized) and _LIST_SKILLS.search(normalized):
            ranks = db.execute(
                f"SELECT min(s.label), count(*) AS frequency FROM skills s JOIN vacancies v ON v.rowid=s.vacancy "
                f"WHERE {condition} GROUP BY s.skill ORDER BY frequency DESC, s.skill LIMIT 10", params,
            ).fetchall()
            lines = [f"{label} — {used} из {count} ({used / count:.1%})" for label, used in ranks]
            if not lines:
                lines = ["В записях этой выборки навыки не выделены."]
            return knowledge_market.answer(f"{title}. Объявлений в выборке — {count}. [AV-archive]\n\n" + "\n".join(lines),
                                           [archive_source], answerMode="data")
        if re.search(r"\b(?:сколько|количество|объем|размер)\b", normalized) and not re.search(r"зарплат|платят", normalized):
            return knowledge_market.answer(f"{title}. Объявлений в выборке — {count}. [AV-archive]",
                                           [archive_source], answerMode="data")

        query = self._examples(db, normalized, condition, params, rag.settings.rag_top_k)
        hits = [self._hit(db, row, meta["revision"]) for row in query]
        if not hits:
            return knowledge_market.answer(f"{title}. Подходящих примеров в архиве нет. [AV-archive]",
                                           [archive_source], answerMode="data")
        try:
            result = rag.answer_from_evidence(
                f"Архивные публикации. Объясни, что показывают примеры и даты. {question}", hits, history=history,
            )
        except LlmUnavailable:
            result = None
        if result:
            return {**result, "answer": f"{title}.\n\n{result['answer']}"}
        lines = [f"{hit.document.text} [{hit.id}]" for hit in hits[:3]]
        sources = [{"id": hit.id, "title": hit.document.title, **hit.document.source} for hit in hits[:3]]
        return knowledge_market.answer(f"{title}.\n\n" + "\n\n".join(lines), sources, answerMode="data")

    @staticmethod
    def _examples(db: sqlite3.Connection, normalized: str, condition: str, params: list, limit: int) -> list[sqlite3.Row]:
        base = f"SELECT v.rowid, v.*, 0.0 AS score FROM vacancies v WHERE {condition}"
        if re.search(r"зарплат|платят|оклад", normalized):
            base += " AND v.salary IS NOT NULL"
        required = _REQUIRED.search(normalized)
        skill = re.split(r"\s+(?:за|в|из|по)\s+", required[1], maxsplit=1)[0].strip() if required else ""
        words = query_terms(skill)[:10]
        if words:
            exact = db.execute(
                base + " AND v.rowid IN (SELECT vacancy FROM skills WHERE skill=?) ORDER BY published DESC, id LIMIT ?",
                [*params, skill_id(skill), limit],
            ).fetchall()
            if exact:
                return exact
            return db.execute(
                base + " AND v.rowid IN (SELECT rowid FROM vacancy_terms WHERE vacancy_terms MATCH ?) "
                "ORDER BY published DESC, id LIMIT ?",
                [*params, ' AND '.join(f'"{word}"' for word in words), limit],
            ).fetchall()
        words = query_terms(normalized)[:24]
        if words:
            ranked = db.execute(
                f"SELECT v.rowid,v.*,-bm25(vacancy_terms) AS score FROM vacancy_terms JOIN vacancies v ON v.rowid=vacancy_terms.rowid "
                f"WHERE vacancy_terms MATCH ? AND v.rowid IN (SELECT rowid FROM ({base})) "
                "ORDER BY bm25(vacancy_terms), v.published DESC, v.id LIMIT ?",
                [' OR '.join(f'"{word}"' for word in words), *params, limit],
            ).fetchall()
            if ranked:
                return ranked
        return db.execute(base + " ORDER BY v.published DESC, v.id LIMIT ?", [*params, limit]).fetchall()

    @staticmethod
    def _hit(db: sqlite3.Connection, row: sqlite3.Row, revision: str) -> Hit:
        skills = [item[0] for item in db.execute("SELECT label FROM skills WHERE vacancy=? ORDER BY label", (row["rowid"],))]
        location = " · ".join(filter(None, (row["region"], row["format"], row["grade"])))
        lines = [f"{row['title']} · {row['employer'] or 'работодатель не указан'}",
                 f"Архив, публикация {row['published']}", location]
        if skills:
            lines.append("Навыки: " + ", ".join(skills))
        if row["minimum"] is not None or row["maximum"] is not None:
            bounds = [f"от {row['minimum']:g}" if row["minimum"] is not None else "",
                      f"до {row['maximum']:g}" if row["maximum"] is not None else ""]
            lines.append("Опыт в годах: " + " ".join(filter(None, bounds)))
        if row["salary"]:
            lines.append("Оплата по объявлению: " + row["salary"])
        source = {"kind": "archive", "url": archive_url(row["url"]), "version": revision, "section": ATTRIBUTION}
        return Hit(Document(f"AV-{row['id']}", row["title"], "\n".join(filter(None, lines)), source), row["score"], {})
