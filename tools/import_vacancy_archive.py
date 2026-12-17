"""Import the pinned Trudvsem archive once. The server only needs the resulting SQLite file."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.backend.config import Settings  # noqa: E402
from app.backend.market_skills import display_label, skill_id  # noqa: E402
from app.backend.rag.text import terms  # noqa: E402
from app.backend.vacancy_archive import DATASET, REVISION, SCHEMA  # noqa: E402

YEARS = range(2015, 2027)


def shard(cache: Path, year: int) -> Path:
    filename = cache / f"{year}.parquet"
    if filename.is_file():
        return filename
    partial = filename.with_suffix(".partial")
    url = f"{DATASET}/resolve/{REVISION}/data/trudvsem/{year}.parquet"
    with urlopen(url, timeout=60) as response, partial.open("wb") as output:
        shutil.copyfileobj(response, output)
    partial.replace(filename)
    return filename


def salary(low: int | None, high: int | None, currency: str | None, tax: str | None, period: str | None) -> str | None:
    if not currency or not (low or high):
        return None
    if low and high:
        amount = f"{low}–{high}" if low != high else str(low)
    else:
        amount = f"от {low}" if low else f"до {high}"
    return " · ".join(filter(None, (f"{amount} {currency}", tax, period)))


def build(files: list[Path], target: Path) -> tuple[int, str, str]:
    import duckdb

    with closing(duckdb.connect()) as parquet, closing(sqlite3.connect(target)) as db, db:
        rows = parquet.execute("""
            SELECT vacancy_id, role, grade, published_date::VARCHAR, title, employer_name,
                   region, work_format, url, experience_min, experience_max, skills,
                   salary_from, salary_to, salary_currency, salary_gross_net, salary_period
            FROM read_parquet(?)
            WHERE feed IN ('trudvsem','trudvsem_snapshot') AND extraction_valid
              AND vacancy_id IS NOT NULL AND published_date IS NOT NULL
              AND role NOT IN ('non_it') AND nullif(trim(title), '') IS NOT NULL
            QUALIFY row_number() OVER (PARTITION BY vacancy_id ORDER BY version_date DESC NULLS LAST, published_date DESC)=1
            ORDER BY vacancy_id
        """, [[str(file) for file in files]])
        db.executescript(SCHEMA)
        db.execute("INSERT INTO metadata VALUES ('revision', ?)", (REVISION,))
        for row in rows.fetchall():
            identifier, role, grade, published, title, employer, region, work_format, url, low, high, skills, *offer = row
            if not re.fullmatch(r"[\w-]{1,90}", identifier, flags=re.ASCII):
                continue
            vacancy = db.execute(
                "INSERT INTO vacancies VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (identifier, role, grade, published, title, employer, region, work_format, url, low, high, salary(*offer)),
            ).lastrowid
            labels = {}
            for label in skills or []:
                if label and label.strip():
                    labels.setdefault(skill_id(label), display_label(label))
            db.executemany("INSERT INTO skills VALUES (?,?,?)", [(vacancy, name, label) for name, label in labels.items()])
            evidence = " ".join(filter(None, (title, role, grade, region, work_format, *labels.values())))
            db.execute("INSERT INTO vacancy_terms(rowid, terms) VALUES (?,?)", (vacancy, " ".join(terms(evidence))))
        count, start, end = db.execute("SELECT count(*), min(published), max(published) FROM vacancies").fetchone()
        if not count:
            raise ValueError("The input contained no archival IT vacancies")
        return count, start, end


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--years", nargs="+", type=int, choices=YEARS, default=list(YEARS))
    parser.add_argument("--output", type=Path, default=Settings.from_env().vacancy_archive_path)
    options = parser.parse_args()
    cache = options.output.parent / "vacancy-archive-downloads" / REVISION
    cache.mkdir(parents=True, exist_ok=True)
    files = [shard(cache, year) for year in sorted(set(options.years))]
    with NamedTemporaryFile(dir=options.output.parent, suffix=".sqlite3", delete=False) as handle:
        pending = Path(handle.name)
    try:
        count, start, end = build(files, pending)
        os.replace(pending, options.output)
    finally:
        pending.unlink(missing_ok=True)
    print(f"Imported {count} distinct IT vacancies ({start} – {end}) into {options.output}")


if __name__ == "__main__":
    main()
