"""Shared deterministic text normalization helpers for local retrieval."""

import re

_SEARCH_TOKEN = re.compile(r"[\w'-]+", re.UNICODE)


def search_tokens(text: str) -> set[str]:
    """Return unique case-folded lexical tokens using exact token boundaries."""
    return {
        token.casefold()
        for token in _SEARCH_TOKEN.findall(text)
        if any(character.isalnum() for character in token)
    }
