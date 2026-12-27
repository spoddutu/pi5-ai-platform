from __future__ import annotations

import re

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def clean_html_for_extraction(html: str) -> str:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return _clean_html_regex(html)

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    return _normalize_whitespace(text)


def extract_main_html_snippet(html: str) -> str:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        return html

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    article = soup.find("article") or soup.find("main") or soup.body
    if article is None:
        return str(soup)
    return str(article)


def _clean_html_regex(html: str) -> str:
    text = _TAG_RE.sub(" ", html)
    return _normalize_whitespace(text)


def _normalize_whitespace(text: str) -> str:
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)