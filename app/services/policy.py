"""Bounded local lexical retrieval over the approved policy PDFs."""

import re
from pathlib import Path

from pypdf import PdfReader

from app.core.config import PROJECT_ROOT
from app.schemas.policy import PolicyExcerpt

POLICY_FILES = (
    "Employee_Handbook.pdf",
    "Employee_Leave_Policy.pdf",
    "IT_Security_Policy.pdf",
    "Travel_and_Expense_Reimbursement_Policy.pdf",
    "Work_From_Home_Policy.pdf",
)
MAX_RESULTS = 5
MAX_EXCERPT_LENGTH = 1200
_WORD = re.compile(r"[\w'-]+", re.UNICODE)
_PARAGRAPHS = re.compile(r"\n\s*\n")


class PolicyRetrievalFailure(Exception):
    """Policy source could not be read or extracted safely."""


def _extract_pages(path: Path) -> list[str]:
    reader = PdfReader(str(path))
    pages = [page.extract_text() or "" for page in reader.pages]
    if not pages or not any(text.strip() for text in pages):
        raise PolicyRetrievalFailure("Policy document contained no extractable text")
    return pages


def search_policy_documents(query: str) -> list[PolicyExcerpt]:
    """Rank actual page excerpts by query-term coverage, with deterministic bounds."""
    terms = {term.casefold() for term in _WORD.findall(query)}
    if not terms:
        return []
    root = (PROJECT_ROOT / "data" / "policies").resolve()
    scored: list[tuple[float, str, int, str]] = []
    try:
        for filename in POLICY_FILES:
            path = (root / filename).resolve()
            if path.parent != root or not path.is_file():
                raise PolicyRetrievalFailure("Approved policy source is unavailable")
            for page_number, page_text in enumerate(_extract_pages(path), start=1):
                for paragraph in _PARAGRAPHS.split(page_text):
                    excerpt = " ".join(paragraph.split())
                    if not excerpt:
                        continue
                    found = {term for term in terms if term in excerpt.casefold()}
                    if not found:
                        continue
                    score = len(found) / len(terms)
                    if len(excerpt) > MAX_EXCERPT_LENGTH:
                        excerpt = excerpt[:MAX_EXCERPT_LENGTH].rsplit(" ", 1)[0]
                    scored.append((score, filename, page_number, excerpt))
    except PolicyRetrievalFailure:
        raise
    except Exception as exc:
        raise PolicyRetrievalFailure("Policy documents could not be extracted") from exc
    scored.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
    return [
        PolicyExcerpt(source=source, page=page, excerpt=excerpt, score=score)
        for score, source, page, excerpt in scored[:MAX_RESULTS]
    ]
