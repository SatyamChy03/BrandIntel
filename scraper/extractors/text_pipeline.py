from __future__ import annotations

import re
from urllib.parse import urlparse

_PRIORITY_PATHS = [
    "/", "/about", "/about-us", "/pricing", "/plans", "/services",
    "/contact", "/team", "/our-team", "/product", "/features",
]

# Strip markdown image tags: ![alt](url)
_MD_IMAGE_RE = re.compile(r'!\[[^\]]*\]\([^)]+\)')
# Convert markdown links to plain text: [text](url) → text
_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\([^)]+\)')
# Collapse 3+ blank lines into 2
_MULTI_BLANK_RE = re.compile(r'\n{3,}')


def clean_markdown(text: str) -> str:
    text = _MD_IMAGE_RE.sub('', text)
    text = _MD_LINK_RE.sub(r'\1', text)
    text = _MULTI_BLANK_RE.sub('\n\n', text)
    return text.strip()


def deduplicate_paragraphs(text: str, seen: set[str]) -> str:
    paragraphs = [p.strip() for p in text.split("\n") if len(p.strip()) > 20]
    unique = []
    for p in paragraphs:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return "\n".join(unique)


def _path_priority(url: str) -> int:
    path = urlparse(url).path.lower().rstrip("/") or "/"
    for i, candidate in enumerate(_PRIORITY_PATHS):
        if path == candidate:
            return i
    return len(_PRIORITY_PATHS)


def priority_sort_pages(pages: dict[str, str]) -> list[tuple[str, str]]:
    return sorted(pages.items(), key=lambda kv: _path_priority(kv[0]))


def build_llm_text(markdown_pages: dict[str, str], max_chars: int = 15_000) -> str:
    """Build clean text for the LLM from a URL→markdown dict."""
    seen: set[str] = set()
    parts: list[str] = []
    total = 0

    for url, md in priority_sort_pages(markdown_pages):
        cleaned = clean_markdown(md)
        unique_text = deduplicate_paragraphs(cleaned, seen)
        if not unique_text:
            continue
        remaining = max_chars - total
        if remaining <= 0:
            break
        chunk = unique_text[:remaining]
        parts.append(chunk)
        total += len(chunk)

    result = "\n\n".join(parts)
    if len(result) >= max_chars:
        result = result[:max_chars] + "..."
    return result
