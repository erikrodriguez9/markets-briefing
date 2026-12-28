"""Build and open the desktop pop-up player (player/BriefingPlayer.swift)."""

from __future__ import annotations

import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
SOURCE = PROJECT_DIR / "player" / "BriefingPlayer.swift"
APP = PROJECT_DIR / "build" / "Briefing Player.app"

_INFO = {
    "CFBundleExecutable": "BriefingPlayer",
    "CFBundleIdentifier": "local.markets-briefing.player",
    "CFBundleName": "Briefing Player",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "1.0",
    "LSMinimumSystemVersion": "13.0",
    "LSUIElement": True,  # no Dock icon
    "NSHighResolutionCapable": True,
}


def build_app(source: Path = SOURCE, app: Path = APP) -> Path:
    """Compile the player if it is missing or older than its source."""
    binary = app / "Contents" / "MacOS" / "BriefingPlayer"
    if binary.is_file() and binary.stat().st_mtime >= source.stat().st_mtime:
        return app

    app.parent.mkdir(parents=True, exist_ok=True)
    # Built aside and moved into place, so a failed build keeps the old app.
    with tempfile.TemporaryDirectory(dir=app.parent) as tmp:
        new = Path(tmp) / app.name
        (new / "Contents" / "MacOS").mkdir(parents=True)
        (new / "Contents" / "Info.plist").write_bytes(plistlib.dumps(_INFO))
        for cmd in (
            ["swiftc", "-O", str(source), "-o", str(new / "Contents" / "MacOS" / "BriefingPlayer")],
            ["codesign", "--force", "--sign", "-", str(new)],
        ):
            subprocess.run(cmd, check=True, timeout=180, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        if app.exists():
            shutil.rmtree(app)
        new.rename(app)
    return app


def open_player(audio_path: str | Path) -> None:
    """Show the pop-up for ``audio_path``. It starts paused."""
    app = build_app()
    # `open` hands the app to macOS, so it outlives the scheduled job.
    subprocess.run(
        ["open", "-n", str(app), "--args", str(Path(audio_path).resolve())],
        check=True, timeout=30,
    )
