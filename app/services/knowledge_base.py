"""Bounded deterministic lexical retrieval over the approved Markdown guides."""

import re
from pathlib import Path

from app.core.config import PROJECT_ROOT
from app.schemas.knowledge_base import KnowledgeBaseExcerpt

KNOWLEDGE_BASE_FILES = (
    "laptop_crash_guide.md", "mfa_setup_guide.md", "outlook_email_issues.md",
    "password_reset_guide.md", "printer_troubleshooting.md", "slow_computer_guide.md",
    "vpn_troubleshooting.md", "wifi_troubleshooting.md",
)
MAX_RESULTS = 5
MAX_EXCERPT_LENGTH = 1200
_WORD = re.compile(r"[\w'-]+", re.UNICODE)
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")


class KnowledgeBaseRetrievalFailure(Exception):
    """An approved KB source could not be loaded safely."""


def _load_chunks(path: Path) -> list[tuple[str, str]]:
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    headings: list[tuple[int, str]] = []
    chunks: list[tuple[str, list[str]]] = []
    current: list[str] = []
    current_heading = ""

    def flush() -> None:
        nonlocal current
        if current and any(line.strip() for line in current):
            chunks.append((current_heading, current))
        current = []

    for line in lines:
        match = _HEADING.match(line)
        if match:
            flush()
            level, title = len(match.group(1)), match.group(2).strip()
            headings[:] = [(n, h) for n, h in headings if n < level]
            headings.append((level, title))
            current_heading = " > ".join(h for _, h in headings)
        elif not line.strip():
            flush()
        else:
            current.append(line.strip())
    flush()
    if not text.strip():
        raise KnowledgeBaseRetrievalFailure("Knowledge-base source is empty")
    return [(heading, " ".join(lines)) for heading, lines in chunks]


def search_knowledge_base(query: str) -> list[KnowledgeBaseExcerpt]:
    terms = {term.casefold() for term in _WORD.findall(query)}
    if not terms:
        return []
    root = (PROJECT_ROOT / "data" / "knowledge_base").resolve()
    ranked: list[tuple[float, str, str, str]] = []
    try:
        for filename in KNOWLEDGE_BASE_FILES:
            path = (root / filename).resolve()
            if path.parent != root or not path.is_file():
                raise KnowledgeBaseRetrievalFailure("Approved knowledge source is unavailable")
            for heading, text in _load_chunks(path):
                matched = {term for term in terms if term in text.casefold() or term in heading.casefold()}
                if not matched:
                    continue
                score = len(matched) / len(terms)
                excerpt = " ".join(text.split())
                if len(excerpt) > MAX_EXCERPT_LENGTH:
                    excerpt = excerpt[:MAX_EXCERPT_LENGTH].rsplit(" ", 1)[0]
                ranked.append((score, filename, heading, excerpt))
    except KnowledgeBaseRetrievalFailure:
        raise
    except Exception as exc:
        raise KnowledgeBaseRetrievalFailure("Knowledge-base sources could not be loaded") from exc
    ranked.sort(key=lambda row: (-row[0], row[1], row[2], row[3]))
    return [KnowledgeBaseExcerpt(source=s, heading=h, excerpt=e, score=score)
            for score, s, h, e in ranked[:MAX_RESULTS]]
