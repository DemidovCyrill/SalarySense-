"""Refresh the local reference subset from the European Commission ESCO API."""

from __future__ import annotations

import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import UUID

VERSION = "v1.2.1"
API = "https://ec.europa.eu/esco/api/resource/occupation"
BASE_URI = "http://data.europa.eu/esco/"
DESTINATION = Path(__file__).resolve().parents[1] / "app" / "data" / "esco.json"

# Curated links to related occupations, pinned by URI rather than search rank.
OCCUPATIONS = {
    "frontend": ("866c7813-2c03-47d7-9bdc-192cfbace57c", "user interface developer"),
    "backend": ("f2b15a0e-e65a-438a-affb-29b9d50b77d1", "software developer"),
    "mobile": ("2ed56c3f-61d6-4f7e-9ef8-8849eb102e4c", "mobile application developer"),
    "qa": ("0ab5c12c-c1c1-4772-8345-aa287d0e391d", "ICT test analyst"),
    "devops": ("cc867bee-ab5c-427f-9244-f7a204d9574b", "cloud DevOps engineer"),
    "security": ("0464b062-cea6-4164-b10d-956c61956ae7", "ICT security administrator"),
    "analyst": ("d3edb8f8-3a06-47a0-8fb9-9b212c006aa2", "data analyst"),
    "ml": ("35553663-deab-4d9a-bf22-15c1625d28e8", "artificial intelligence engineer"),
    "designer": ("96e20037-0a25-4bf6-a25e-808d1605d890", "user interface designer"),
    "pm": ("a79170ad-0b7b-4697-864f-1748359aa10a", "ICT product manager"),
}


def fetch_occupation(uri: str) -> dict:
    query = urlencode({"uri": uri, "language": "en", "selectedVersion": VERSION})
    for backoff in (0, 1, 3):
        time.sleep(backoff)
        try:
            with urlopen(f"{API}?{query}", timeout=12) as response:
                return json.load(response)
        except HTTPError:
            raise
        except (URLError, TimeoutError):
            if backoff == 3:
                raise
    raise AssertionError("Unreachable retry state")


def import_occupation(uuid: str, title: str) -> dict:
    uri = f"{BASE_URI}occupation/{uuid}"
    entry = fetch_occupation(uri)
    if entry["uri"] != uri or entry["title"] != title:
        raise ValueError(f"Review the ESCO mapping for {title}: received {entry['title']}")
    skills = {}
    for relation in entry["_links"]["hasEssentialSkill"]:
        skill_uri = relation["uri"]
        prefix = f"{BASE_URI}skill/"
        if not skill_uri.startswith(prefix) or not relation["title"].strip():
            raise ValueError(f"Invalid skill relation for {uri}")
        skill_id = str(UUID(skill_uri.removeprefix(prefix)))
        skills[skill_id] = {"uri": skill_uri, "title": relation["title"]}
    if not skills:
        raise ValueError(f"No essential skills for {uri}")
    return {
        "uri": uri,
        "title": title,
        "skills": sorted(
            skills.values(),
            key=lambda row: (
                row["title"].casefold(),
                row["uri"],
            ),
        ),
    }


def main() -> None:
    occupations = {}
    for role, (uuid, title) in OCCUPATIONS.items():
        occupations[role] = import_occupation(uuid, title)
        print(f"{role}: {len(occupations[role]['skills'])} essential skills", flush=True)
    snapshot = {
        "version": VERSION,
        "language": "en",
        "url": "https://esco.ec.europa.eu/en",
        "attribution": "This service uses the ESCO classification of the European Commission.",
        "occupations": occupations,
    }
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    # Finish all API requests before replacing the checked-in snapshot.
    temporary = DESTINATION.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temporary.replace(DESTINATION)


if __name__ == "__main__":
    main()
