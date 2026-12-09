"""HTML boilerplate stripping, whitespace normalization, and date parsing helpers."""

from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from bs4 import BeautifulSoup, Tag

_STRIP_TAGS = ("script", "style", "noscript", "svg", "iframe", "nav", "header", "footer", "aside", "form")
_NOISE_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search"}
_NOISE_TOKEN_RE = re.compile(
    r"(?:^|[\s_-])(ad|ads|advert|advertisement|promo|sponsor|sponsored|cookie|consent|newsletter|subscribe|sidebar|menu|navbar|breadcrumb|share|social)(?:$|[\s_-])",
    re.IGNORECASE,
)


def _is_noise_element(tag: Tag) -> bool:
    """Return True when a DOM element looks like navigation, cookie, or ad boilerplate."""
    if not isinstance(tag, Tag) or tag.attrs is None:
        return False
    if tag.name in ("html", "body", "main", "article"):
        return False

    role = str(tag.get("role", "")).strip().lower()
    if role in _NOISE_ROLES:
        return True

    classes = tag.get("class") or []
    class_str = " ".join(classes) if isinstance(classes, list) else str(classes)
    el_id = str(tag.get("id") or "")
    combined = f"{class_str} {el_id}".strip()
    return bool(combined and _NOISE_TOKEN_RE.search(combined))


def extract_clean_text(raw_html_or_text: str, content_selector: str | None = None) -> str:
    """Extract readable plain text from HTML or raw text, removing navbars, ads, and scripts."""
    if not raw_html_or_text or not raw_html_or_text.strip():
        return ""

    # Fast path when input has no HTML tags or entities to decode
    if "<" not in raw_html_or_text and ">" not in raw_html_or_text:
        return normalize_whitespace(html.unescape(raw_html_or_text))

    soup = BeautifulSoup(raw_html_or_text, "html.parser")

    target: Tag | BeautifulSoup = soup
    if content_selector:
        selected = soup.select_one(content_selector)
        if selected is not None:
            target = selected

    for tag in target.find_all(_STRIP_TAGS):
        tag.decompose()

    for tag in list(target.find_all(True)):
        if tag.parent is not None and _is_noise_element(tag):
            tag.decompose()

    raw_text = target.get_text(separator="\n")
    return normalize_whitespace(html.unescape(raw_text))


def normalize_whitespace(text: str) -> str:
    """Collapse redundant whitespace while preserving clean single-newline paragraph breaks."""
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in text.splitlines()]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty)


def parse_datetime(value: str | time.struct_time | datetime | None) -> datetime | None:
    """Parse common feed/HTML date representations into a timezone-aware UTC datetime."""
    if value is None:
        return None

    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)

    if isinstance(value, time.struct_time):
        return datetime(*value[:6], tzinfo=timezone.utc)

    text = str(value).strip()
    if not text:
        return None

    # ISO-8601 (including trailing Z)
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass

    # RFC 2822 (RSS pubDate)
    try:
        dt = parsedate_to_datetime(text)
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass

    # Common human-readable blog date formats
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    return None
