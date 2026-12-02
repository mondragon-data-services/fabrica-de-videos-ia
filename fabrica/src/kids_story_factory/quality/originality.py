"""Originality (section 33): detect stories too similar to earlier productions.

Character names are normalised away, so renaming the hero does not make a copy "new".
Lexical fingerprints today; the `similarity` function is the seam for embeddings later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from kids_story_factory.database import Database
from kids_story_factory.models import QualityCheck, StoryScript
from kids_story_factory.utils import canonical_json, sha256_text, tokenize

_STOP = {"the", "a", "an", "and", "of", "to", "in", "o", "a", "os", "as", "e", "de", "do", "da", "um", "uma", "que",
         "com", "para", "no", "na", "el", "la", "y", "en", "se", "ele", "ela", "eles", "he", "she", "they", "it", "was"}


def _normalise(text: str, names: list[str]) -> list[str]:
    lowered = text
    for name in sorted(names, key=len, reverse=True):
        lowered = re.sub(rf"\b{re.escape(name)}\b", " charname ", lowered, flags=re.IGNORECASE)
    return [t for t in tokenize(lowered) if t not in _STOP]


def _shingles(tokens: list[str], size: int = 3) -> set[str]:
    return {" ".join(tokens[i:i + size]) for i in range(max(0, len(tokens) - size + 1))}


def jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass
class Fingerprint:
    title: set[str]
    logline: set[str]
    moral: set[str]
    narration: set[str]
    structure: list[str]
    species: list[str]

    def to_json(self) -> dict[str, Any]:
        return {"title": sorted(self.title), "logline": sorted(self.logline), "moral": sorted(self.moral),
                "narration": sorted(self.narration), "structure": self.structure, "species": self.species}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Fingerprint:
        return cls(title=set(data.get("title", [])), logline=set(data.get("logline", [])),
                   moral=set(data.get("moral", [])), narration=set(data.get("narration", [])),
                   structure=list(data.get("structure", [])), species=list(data.get("species", [])))


def fingerprint(script: StoryScript) -> Fingerprint:
    names = [c.name for c in script.characters]
    return Fingerprint(
        title=set(_normalise(script.title, names)),
        logline=set(_normalise(script.logline, names)),
        moral=set(_normalise(script.moral, names)),
        narration=_shingles(_normalise(script.full_narration, names)),
        structure=[f"{s.beat}:{' '.join(_normalise(s.purpose, names)[:6])}" for s in script.scenes],
        species=sorted(c.species.lower() for c in script.characters),
    )


def similarity(a: Fingerprint, b: Fingerprint) -> float:
    structure = jaccard(set(a.structure), set(b.structure))
    species = jaccard(set(a.species), set(b.species))
    score = (0.40 * jaccard(a.narration, b.narration) + 0.20 * jaccard(a.logline, b.logline)
             + 0.10 * jaccard(a.title, b.title) + 0.10 * jaccard(a.moral, b.moral)
             + 0.10 * structure + 0.10 * species)
    return round(score, 4)


class OriginalityChecker:
    def __init__(self, db: Database, max_similarity: float) -> None:
        self.db = db
        self.max_similarity = max_similarity

    def check(self, story_id: str, script: StoryScript, content_type: str = "KIDS") -> QualityCheck:
        """Compared only with stories of the same content type."""
        current = fingerprint(script)
        matches = []
        import json

        for row in self.db.list_originality(exclude_story_id=story_id, content_type=content_type):
            other = Fingerprint.from_json(json.loads(row["fingerprint"]))
            score = similarity(current, other)
            matches.append({"story_id": row["story_id"], "title": row["title"], "similarity": score})
        matches.sort(key=lambda m: m["similarity"], reverse=True)
        top = matches[0]["similarity"] if matches else 0.0
        status = "FAIL" if top > self.max_similarity else ("WARN" if top > self.max_similarity * 0.75 else "PASS")
        return QualityCheck(check_type="originality", status=status, score=round(1.0 - top, 4), critical=True,
                            details={"max_similarity": top, "threshold": self.max_similarity, "closest": matches[:3],
                                     "compared": len(matches)})

    def register(self, story_id: str, script: StoryScript, content_type: str = "KIDS") -> None:
        fp = fingerprint(script)
        self.db.upsert_originality(story_id, title=script.title, logline=script.logline,
                                   characters=[f"{c.name}:{c.species}" for c in script.characters],
                                   structure=fp.structure, moral=script.moral,
                                   fingerprint=canonical_json(fp.to_json()), content_type=content_type)

    @staticmethod
    def content_id(script: StoryScript) -> str:
        return sha256_text(script.full_narration)
