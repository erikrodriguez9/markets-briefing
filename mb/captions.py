"""Estimate subtitle timings for a briefing and save them next to its mp3.

The recording is one continuous take, so it carries no timing information.
Each sentence is therefore spoken separately to a temporary file, purely to
measure it, and the lengths are scaled to fit the real recording.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAX_CHARS = 76          # about two lines in the player
# `say` pauses about this long between sentences, which measuring them one at a
# time misses.
SENTENCE_PAUSE = 0.65
MEASURE_TIMEOUT = 120   # seconds for all sentences together

_BREAK = re.compile(r"(?<=[.!?])[\"'”’)]*\s+(?=[\"'“‘(]?[A-Z0-9])")
_ABBREVIATION = re.compile(
    r"(?:\b(?:[A-Za-z]\.)+|\b(?:Mr|Mrs|Ms|Dr|Prof|Sen|Rep|Gov|Gen|St|Jr|Sr|vs|No|Inc|Corp|Co|Ltd)\.)$")


def split_sentences(script: str) -> list[str]:
    sentences = []
    for paragraph in re.split(r"\n\s*\n", script):
        text = " ".join(paragraph.split())
        start = 0
        for match in _BREAK.finditer(text):
            if _ABBREVIATION.search(text[start:match.start()]):
                continue
            sentences.append(text[start:match.end()].strip())
            start = match.end()
        if text[start:]:
            sentences.append(text[start:])
    return sentences


def split_caption(text: str) -> list[str]:
    """Halve ``text`` until each piece fits, preferring to break at punctuation."""
    if len(text) <= MAX_CHARS:
        return [text]
    middle = len(text) / 2
    spaces = [m.start() for m in re.finditer(" ", text)]
    if not spaces:
        return [text]

    def cost(i: int) -> float:
        return abs(i - middle) - (len(text) * 0.15 if text[i - 1] in ",;:—" else 0)

    cut = min(spaces, key=cost)
    return split_caption(text[:cut]) + split_caption(text[cut + 1:])


def _measure(sentences: list[str]) -> list[float]:
    """Seconds ``say`` takes to speak each sentence."""
    deadline = time.monotonic() + MEASURE_TIMEOUT
    with tempfile.TemporaryDirectory() as tmp:
        def measure(item: tuple[int, str]) -> float:
            text_path = Path(tmp) / f"{item[0]}.txt"
            wav_path = text_path.with_suffix(".wav")
            text_path.write_text(item[1], encoding="utf-8")
            subprocess.run(
                ["say", "-f", str(text_path), "-o", str(wav_path),
                 "--file-format=WAVE", "--data-format=LEI16@22050"],
                check=True, timeout=max(deadline - time.monotonic(), 0.1),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            with wave.open(str(wav_path)) as wav:
                return wav.getnframes() / wav.getframerate()

        with ThreadPoolExecutor(max_workers=4) as pool:
            return list(pool.map(measure, enumerate(sentences)))


def _audio_seconds(path: Path) -> float:
    out = subprocess.run(
        ["afinfo", str(path)], check=True, timeout=30, capture_output=True, text=True).stdout
    match = re.search(r"duration: ([\d.]+) sec", out)
    if not match:
        raise ValueError(f"could not read the length of {path}")
    return float(match[1])


def make_cues(
    sentences: list[str], lengths: list[float], total: float, pause: float = 0.0,
) -> list[dict]:
    """Spread the sentences, each followed by ``pause``, over ``total`` seconds."""
    scale = total / (sum(lengths) + pause * (len(lengths) - 1))
    cues, now = [], 0.0
    for sentence, length in zip(sentences, lengths, strict=True):
        pieces = split_caption(sentence)
        size = sum(len(p) for p in pieces)
        for piece in pieces:
            end = now + length * scale * len(piece) / size
            cues.append({"start": round(now, 2), "end": round(end, 2), "text": piece})
            now = end
        now += pause * scale
    return cues


def _time_script(script: str, audio: Path) -> list[dict]:
    sentences = split_sentences(script)
    total = _audio_seconds(audio)
    pause = SENTENCE_PAUSE
    try:
        lengths = _measure(sentences)
    except (OSError, EOFError, subprocess.SubprocessError, wave.Error) as exc:
        print(f"warning: estimating subtitle times from text length: {exc}", file=sys.stderr)
        lengths = [float(len(s)) for s in sentences]
        pause = 0.0
    return make_cues(sentences, lengths, total, pause)


def write_captions(script: str, audio_path: str | Path, digest: list[dict]) -> Path:
    """Write ``briefing_<date>.json`` next to the mp3 and return its path. It
    holds the subtitles and the bullet-point ``digest`` shown in the player.
    """
    audio = Path(audio_path)
    try:
        cues = _time_script(script, audio)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"warning: no subtitles: {exc}", file=sys.stderr)
        cues = []
    path = audio.with_suffix(".json")
    path.write_text(
        json.dumps({"cues": cues, "summary": digest}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return path
