"""Keep only the most recent briefings and remove everything older.

    python3 -m mb.cleanup             # dry run: list what would be removed
    python3 -m mb.cleanup --delete    # actually remove it

A briefing is identified by the date in ``audio/briefing_<YYYY-MM-DD>.mp3``. The
newest ``KEEP_BRIEFINGS`` dates are kept, however far apart they are. For older
ones this removes the mp3, its ``.json`` subtitles and the matching runs (articles,
script, status lines) in ``logs/briefing.log``. Nothing else is ever touched.
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

# How many briefings to keep. Must be at least 1.
KEEP_BRIEFINGS = 5

PROJECT_DIR = Path(__file__).resolve().parent.parent

_FILE_NAME = re.compile(r"briefing_(\d{4}-\d{2}-\d{2})(\.mp3|\.json)")
_RUN_START = re.compile(rb"(\d{4}-\d{2}-\d{2}) \d{2}:\d{2}:\d{2} === START ===\s*")
_RUN_AUDIO = re.compile(rb"wrote audio to .*briefing_(\d{4}-\d{2}-\d{2})\.mp3\s*")


@dataclass
class LogRun:
    started: str     # START line's date and time
    day: date        # briefing date, or the start date if no briefing was saved
    saved: bool      # whether the run produced a briefing
    text: bytes


@dataclass
class Plan:
    keep: list[date]          # newest first
    audio: list[Path]         # mp3 files to delete, oldest first
    captions: list[Path]      # subtitle files to delete, oldest first
    runs: list[LogRun]        # log runs to remove, oldest first
    log_path: Path
    log_after: bytes          # log contents once those runs are removed


def find_files(audio_dir: Path, suffix: str) -> dict[date, Path]:
    """Map briefing date to its mp3 or json file, ignoring any other files."""
    found: dict[date, Path] = {}
    if not audio_dir.is_dir():
        return found
    for path in audio_dir.iterdir():
        match = _FILE_NAME.fullmatch(path.name)
        if not match or match[2] != suffix or path.is_symlink() or not path.is_file():
            continue
        try:
            found[date.fromisoformat(match[1])] = path
        except ValueError:
            continue
    return found


def split_log(data: bytes) -> tuple[bytes, list[LogRun]]:
    """Split the log into any text before the first run, and the runs."""
    chunks: list[list[bytes]] = [[]]
    for line in data.splitlines(keepends=True):
        if _RUN_START.fullmatch(line):
            chunks.append([])
        chunks[-1].append(line)

    runs = []
    for lines in chunks[1:]:
        day = _RUN_START.fullmatch(lines[0])[1]
        saved = False
        for line in lines:
            if match := _RUN_AUDIO.fullmatch(line):
                day, saved = match[1], True
        runs.append(LogRun(
            started=lines[0][:19].decode(),
            day=date.fromisoformat(day.decode()),
            saved=saved,
            text=b"".join(lines),
        ))
    return b"".join(chunks[0]), runs


def make_plan(root: Path = PROJECT_DIR, keep: int = KEEP_BRIEFINGS) -> Plan:
    """Work out what to remove, without changing anything."""
    if keep < 1:
        raise ValueError(f"KEEP_BRIEFINGS must be at least 1, got {keep}")

    audio = find_files(root / "audio", ".mp3")
    captions = find_files(root / "audio", ".json")
    # An empty mp3 is a failed save, so it must not push out a real briefing.
    good = sorted((d for d, p in audio.items() if p.stat().st_size > 0), reverse=True)
    kept = good[:keep]

    log_path = root / "logs" / "briefing.log"
    data = log_path.read_bytes() if log_path.is_file() else b""
    if len(good) <= keep:
        return Plan(kept, [], [], [], log_path, data)

    oldest = kept[-1]
    preamble, runs = split_log(data)
    return Plan(
        keep=kept,
        audio=[audio[d] for d in sorted(audio) if d < oldest],
        captions=[captions[d] for d in sorted(captions) if d < oldest],
        runs=[r for r in runs if r.day < oldest],
        log_path=log_path,
        log_after=preamble + b"".join(r.text for r in runs if r.day >= oldest),
    )


def apply_plan(plan: Plan) -> None:
    if plan.runs:
        # Written in place, not swapped: a process appending to the log keeps
        # writing to the same file.
        plan.log_path.write_bytes(plan.log_after)
    for path in plan.audio + plan.captions:
        path.unlink(missing_ok=True)


def describe(plan: Plan, *, deleted: bool, verbose: bool) -> str:
    verb = "deleted" if deleted else "DRY RUN, would delete"
    kept = ", ".join(str(d) for d in plan.keep) or "none"
    lines = [
        f"cleanup: keeping {len(plan.keep)} briefing(s): {kept}",
        f"cleanup: {verb} {len(plan.audio)} audio file(s), "
        f"{len(plan.captions)} subtitle file(s) and {len(plan.runs)} run(s) in {plan.log_path.name}",
    ]
    if verbose:
        lines += [f"  audio  {p}" for p in plan.audio]
        lines += [f"  subs   {p}" for p in plan.captions]
        lines += [
            f"  log    run started {r.started} "
            f"({f'briefing {r.day}' if r.saved else 'failed, no briefing'})"
            for r in plan.runs
        ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m mb.cleanup", description=(
        f"Remove all but the {KEEP_BRIEFINGS} most recent briefings. "
        "Only lists them unless --delete is given."))
    parser.add_argument("--delete", action="store_true", help="actually delete")
    parser.add_argument("--quiet", action="store_true", help="print totals only")
    args = parser.parse_args(argv)
    try:
        plan = make_plan(keep=KEEP_BRIEFINGS)
        if args.delete:
            apply_plan(plan)
    except (OSError, ValueError) as exc:
        print(f"cleanup error: {exc}", file=sys.stderr)
        return 1
    print(describe(plan, deleted=args.delete, verbose=not args.quiet))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
