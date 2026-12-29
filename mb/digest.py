"""Bullet-point summary of a briefing, grouped by source with article links.

Claude only picks story numbers and writes the bullets. Titles and links are
looked up from the stories that were collected, so a link is never invented.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DIGEST_SYSTEM_PROMPT = """\
You write the reading notes that accompany a spoken markets briefing. You are \
given the finished script and a numbered list of the stories it was written from.

Pick the stories the script actually draws on, most important first: about 10 to \
14 in total. For each, write one bullet: a single plain sentence of at most 25 \
words giving the key fact and, where the script makes it clear, why it matters \
to markets. Use only what the story text and the script say. Do not name the \
outlet, and do not use markdown.
"""

DIGEST_SCHEMA = {
    "type": "object",
    "properties": {
        "bullets": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "story": {"type": "integer", "description": "Number of the story"},
                    "text": {"type": "string", "description": "The bullet"},
                },
                "required": ["story", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["bullets"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Story:
    outlet: str
    title: str
    summary: str
    url: str


def outlet_name(label: str) -> str:
    """"Financial Times (FT) – Markets" -> "Financial Times"."""
    return re.sub(r"\s*\([^)]*\)", "", label.split(" – ")[0]).strip()


def gather_stories(articles, rss_results) -> list[Story]:
    """Every story with a usable link, NYT first and then in feed order."""
    stories = [Story("The New York Times", a.title, a.abstract, a.url) for a in articles]
    for result in rss_results:
        stories += [Story(outlet_name(result.label), i.title, i.summary, i.link)
                    for i in result.items]
    return [s for s in stories if s.url.startswith(("https://", "http://"))]


def digest_request(script: str, stories: list[Story]) -> str:
    listing = "\n\n".join(
        f"[{n}] {s.outlet}: {s.title}\n{s.summary}".rstrip()
        for n, s in enumerate(stories, 1))
    return f"<script>\n{script}\n</script>\n\n<stories>\n{listing}\n</stories>"


def group_bullets(reply: dict, stories: list[Story]) -> list[dict]:
    """Attach titles and links, and group by outlet in the order of ``stories``."""
    groups: dict[str, list[dict]] = {}
    used = set()
    for bullet in reply["bullets"]:
        number, text = bullet["story"], bullet["text"].strip()
        if not text or number in used or not 1 <= number <= len(stories):
            continue
        used.add(number)
        story = stories[number - 1]
        groups.setdefault(story.outlet, []).append(
            {"text": text, "title": story.title, "url": story.url})
    order = list(dict.fromkeys(s.outlet for s in stories))
    return [{"source": o, "items": groups[o]} for o in order if o in groups]
