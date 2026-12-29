"""Supplementary RSS sources for the briefing, fetched with ``feedparser``.

The base tool is stdlib-only; ``feedparser`` is imported lazily so importing
this module never hard-fails. Call sites get an :class:`RSSError` when the
dependency is missing and can carry on with just the NYT material.

``SOURCE_FEEDS`` lists the feeds; add a source by adding an entry. The Economist
has two: "The World in Brief" daily digest, then the "Finance & economics" feed
for when the digest is unavailable (it is bot-gated and often returns 403).

Items are filtered to the last ~24 hours (on Mondays, back to Friday evening) with the same rule the NYT path uses:
an item is kept only when it has a parseable timestamp inside the window;
undated items are dropped.
"""

from __future__ import annotations

import calendar
import html
import http.client
import re
import textwrap
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

RSS_MAX_AGE_HOURS = 24.0
FRIDAY_CUTOFF_HOUR = 18   # Mondays look back to Friday at this local hour
MAX_ITEMS = 15            # newest stories used per source
MAX_ITEMS_MONDAY = 30     # more, so Monday's news doesn't crowd out the weekend's
MAX_SUMMARY_CHARS = 300

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)

# Source label -> feed URLs tried in order; the first that yields items wins.
SOURCE_FEEDS: "dict[str, tuple[str, ...]]" = {
    "Financial Times (FT)": (
        "https://www.ft.com/rss/home",
    ),
    "The Economist": (
        "https://www.economist.com/the-world-in-brief/rss.xml",
        "https://www.economist.com/finance-and-economics/rss.xml",
    ),
    "Financial Times (FT) – Markets": (
        "https://www.ft.com/markets?format=rss",
    ),
    "Bloomberg Markets": (
        "https://feeds.bloomberg.com/markets/news.rss",
    ),
    "The Wall Street Journal (WSJ) – Markets": (
        "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
    ),
    "Federal Reserve": (
        "https://www.federalreserve.gov/feeds/press_all.xml",
    ),
}


class RSSError(RuntimeError):
    """Raised when the optional ``feedparser`` dependency is not installed."""


@dataclass(frozen=True)
class FeedItem:
    source: str
    title: str
    summary: str
    link: str
    published: datetime | None


@dataclass(frozen=True)
class SourceResult:
    label: str
    feed_url: str | None          # URL that actually produced the items
    items: "list[FeedItem]"
    note: str | None              # fallback / failure detail, if any


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _clean(text: str) -> str:
    """Strip HTML tags and collapse whitespace in a feed title/summary."""
    return _WS_RE.sub(" ", _TAG_RE.sub("", html.unescape(text or ""))).strip()


def _entry_dt(entry) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        struct = entry.get(key)
        if struct:
            return datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)
    return None


def _fetch(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": _UA,
            "Accept": "application/rss+xml, application/atom+xml, "
                      "application/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _parse(raw: bytes, label: str) -> "list[FeedItem]":
    import feedparser  # lazy: keeps the base tool import stdlib-only

    parsed = feedparser.parse(raw)
    items: list[FeedItem] = []
    for entry in parsed.entries:
        items.append(
            FeedItem(
                source=label,
                title=_clean(entry.get("title", "")),
                summary=_clean(entry.get("summary", "")),
                link=(entry.get("link") or "").strip(),
                published=_entry_dt(entry),
            )
        )
    return items


def fetch_source(
    label: str,
    urls: "tuple[str, ...]",
    *,
    timeout: float = 20.0,
) -> SourceResult:
    """Try each feed URL in order and return the first that yields any items."""
    try:
        import feedparser  # noqa: F401
    except ImportError as exc:  # pragma: no cover - depends on env
        raise RSSError("feedparser is not installed (pip install feedparser)") from exc

    errors: list[str] = []
    for i, url in enumerate(urls):
        try:
            items = _parse(_fetch(url, timeout), label)
        except urllib.error.HTTPError as exc:
            errors.append(f"{url}: HTTP {exc.code}")
            continue
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            errors.append(f"{url}: {getattr(exc, 'reason', exc)}")
            continue
        if not items:
            errors.append(f"{url}: no entries")
            continue
        note = None
        if i > 0:
            note = "primary feed unavailable (" + "; ".join(errors) + f") — used {url}"
        return SourceResult(label, url, items, note)

    return SourceResult(label, None, [], "; ".join(errors) or "no feeds configured")


def lookback_hours(now: datetime) -> float:
    """How far back to look: 24 hours, or to Friday evening on a Monday.
    ``now`` must be in local time.
    """
    if now.weekday() != 0:
        return RSS_MAX_AGE_HOURS
    friday = (now - timedelta(days=3)).replace(
        hour=FRIDAY_CUTOFF_HOUR, minute=0, second=0, microsecond=0)
    return (now - friday).total_seconds() / 3600


def recent(
    items: "list[FeedItem]",
    *,
    now: datetime,
    max_age_hours: float = RSS_MAX_AGE_HOURS,
) -> "list[FeedItem]":
    """Filter to the last ``max_age_hours`` — same logic as the NYT ``--max-age``
    path: drop undated items and anything older than the cutoff, newest first.
    """
    cutoff = now - timedelta(hours=max_age_hours)
    kept = [it for it in items if it.published and it.published >= cutoff]
    kept.sort(key=lambda it: it.published, reverse=True)
    return kept


def _trim(results: "list[SourceResult]", limit: int) -> "list[SourceResult]":
    """Drop stories already listed by an earlier feed, then keep the newest
    ``limit`` per source with long summaries shortened.
    """
    seen: set[str] = set()
    out = []
    for res in results:
        kept = []
        for it in res.items:
            keys = {k for k in (it.link, it.title.casefold()) if k}
            if keys & seen:
                continue
            seen |= keys
            kept.append(replace(
                it, summary=textwrap.shorten(it.summary, MAX_SUMMARY_CHARS, placeholder=" …")))
        out.append(replace(res, items=kept[:limit]))
    return out


def collect(
    now: datetime,
    *,
    max_age_hours: float = RSS_MAX_AGE_HOURS,
    timeout: float = 20.0,
) -> "list[SourceResult]":
    """Fetch every configured source at once, then age-filter and trim the
    stories. Results keep the order of ``SOURCE_FEEDS``. Raises
    :class:`RSSError` if ``feedparser`` is missing.
    """
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(
            lambda source: fetch_source(*source, timeout=timeout), SOURCE_FEEDS.items()))
    return _trim([
        replace(res, items=recent(res.items, now=now, max_age_hours=max_age_hours))
        for res in results
    ], MAX_ITEMS if max_age_hours <= RSS_MAX_AGE_HOURS else MAX_ITEMS_MONDAY)


def render_section(
    result: SourceResult,
    *,
    now: datetime,
    max_age_hours: float = RSS_MAX_AGE_HOURS,
) -> str:
    """Render one source as a labeled plain-text block for the combined
    briefing text handed to the summarizer.
    """
    from .render import humanize_age  # reuse the NYT age formatter

    lines = [
        "=" * 60,
        f"SOURCE: {result.label.upper()} — RSS, last {max_age_hours:.0f}h",
        "=" * 60,
    ]
    if result.feed_url:
        lines.append(f"feed: {result.feed_url}")
    if result.note:
        lines.append(f"note: {result.note}")
    lines.append("")

    if not result.items:
        lines.append(f"No items in the last {max_age_hours:.0f} hours.")
        return "\n".join(lines) + "\n"

    for it in result.items:
        lines.append(f"  • {it.title}")
        if it.summary:
            lines.append(f"    {it.summary}")
        stamp = f"{it.published:%Y-%m-%d %H:%M UTC}" if it.published else ""
        age = humanize_age(it.published, now)
        meta = " · ".join(b for b in (stamp, age) if b)
        if meta:
            lines.append(f"    {meta}")
        if it.link:
            lines.append(f"    {it.link}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
