#!/usr/bin/env python3
"""Install optional dependencies into this skill's own .venv, never globally.

No arguments or --help makes no changes. --dry-run prints the selected commands.
This installer does not log in, download an ASR model, or install a scheduler.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys
import venv


MIN_PYTHON = (3, 10)
MEDIA_PACKAGES = ("yt-dlp>=2025.10.22,<2027", "faster-whisper>=1.2.1,<2")
DOUYIN_PACKAGES = ("playwright>=1.50,<2",)


class SetupError(RuntimeError):
    """An actionable installation error; never remove a user's environment."""


def venv_python(directory: Path, platform: str | None = None) -> Path:
    if (platform or os.name) == "nt":
        return directory / "Scripts" / "python.exe"
    return directory / "bin" / "python"


def display_command(command: list[str]) -> str:
    if os.name == "nt":
        # Windows copy/paste target is PowerShell, not cmd.exe.
        return "& " + " ".join("'" + value.replace("'", "''") + "'" for value in command)
    return shlex.join(command)


def reject_redirected_directory(path: Path) -> None:
    """Do not install through symlink/junction directories outside the package."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse:
        raise SetupError(f"Refusing a symlink/junction directory: {path}")
    if not stat.S_ISDIR(info.st_mode):
        raise SetupError(f"Expected a directory but found another file: {path}")


def environment(root: Path) -> dict[str, str]:
    env = os.environ.copy()
    # Avoid inherited Python paths, global user packages, pip caches and browser caches.
    for key in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    env.update({
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONNOUSERSITE": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_REQUIRE_VIRTUALENV": "true",
        "PLAYWRIGHT_BROWSERS_PATH": str(root / ".runtime" / "browsers"),
    })
    return env


def selected_packages(media: bool, douyin: bool, browser: bool) -> list[str]:
    packages = list(MEDIA_PACKAGES) if media else []
    if douyin or browser:
        packages.extend(DOUYIN_PACKAGES)
    return packages


def install_commands(python: Path, packages: list[str], browser: bool, wheel: Path) -> list[list[str]]:
    commands = [[str(python), "-m", "pip", "--isolated", "install", "--no-index", "--no-deps",
                 "--upgrade", str(wheel)]]
    if packages:
        commands.extend([
            [str(python), "-m", "pip", "--isolated", "install", "--no-cache-dir", "--upgrade", "pip"],
            [str(python), "-m", "pip", "--isolated", "install", "--no-cache-dir", "--upgrade", *packages],
        ])
    commands.append([str(python), "-m", "pip", "--isolated", "check"])
    if browser:
        # No --with-deps: never elevate or mutate operating-system packages.
        commands.append([str(python), "-m", "playwright", "install", "chromium"])
    return commands


def validate_existing_venv(directory: Path, python: Path, env: dict[str, str]) -> bool:
    reject_redirected_directory(directory)
    if not directory.exists():
        return False
    if not (directory / "pyvenv.cfg").is_file() or not python.is_file():
        raise SetupError(
            f"{directory} exists but is not a complete virtual environment. "
            "Nothing was deleted. Inspect or move it yourself before retrying."
        )
    probe = subprocess.run(
        [str(python), "-I", "-B", "-c", "import json,sys; print(json.dumps({'prefix':sys.prefix,'version':list(sys.version_info[:2])}))"],
        env=env, check=True, capture_output=True, text=True, timeout=30,
    )
    try:
        details = json.loads(probe.stdout)
        prefix = Path(details["prefix"]).resolve()
        version = tuple(details["version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SetupError("Could not verify the existing .venv interpreter.") from exc
    if prefix != directory.resolve():
        raise SetupError("The .venv interpreter does not identify itself as this environment.")
    if version < MIN_PYTHON:
        raise SetupError("Existing .venv uses Python older than 3.10; recreate it manually with Python 3.11 or 3.12.")
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install this skill's optional dependencies in its own .venv. Python 3.11/3.12 recommended.",
        epilog="Example: python scripts/setup_env.py --media --douyin --browser. No flags means no changes.",
    )
    parser.add_argument("--media", action="store_true", help="Install yt-dlp and faster-whisper (does not download an ASR model).")
    parser.add_argument("--core-only", action="store_true", help="Only install the bundled offline core; no network dependency install.")
    parser.add_argument("--douyin", action="store_true", help="Install Playwright for the Douyin collector; use existing Chrome/Edge if available.")
    parser.add_argument("--browser", action="store_true", help="Also install Chromium into .runtime/browsers (implies --douyin).")
    parser.add_argument("--dry-run", action="store_true", help="Print commands without creating files or contacting the network.")
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    packages = selected_packages(args.media, args.douyin, args.browser)
    if not packages and not args.core_only:
        parser.print_help()
        return 0
    if sys.version_info[:2] < MIN_PYTHON:
        print("ERROR: Python 3.10+ is required; Python 3.11 or 3.12 is recommended.", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parent.parent
    directory = root / ".venv"
    python = venv_python(directory)
    wheels = sorted((root / "wheels").glob("social_video_knowledge-*.whl"))
    if len(wheels) != 1:
        print("ERROR: Expected exactly one bundled core wheel. Re-extract the complete ZIP.", file=sys.stderr)
        return 1
    commands = install_commands(python, packages, args.browser, wheels[0])
    if args.dry_run:
        print(f"Would create/reuse the package-local virtual environment: {directory}")
        print(f"PLAYWRIGHT_BROWSERS_PATH={root / '.runtime' / 'browsers'}")
        for command in commands:
            print(display_command(command))
        return 0
    env = environment(root)
    try:
        reject_redirected_directory(root / ".runtime")
        reject_redirected_directory(root / ".runtime" / "browsers")
        if not validate_existing_venv(directory, python, env):
            print(f"Creating local virtual environment: {directory}", flush=True)
            venv.EnvBuilder(with_pip=True, clear=False, symlinks=False).create(directory)
            validate_existing_venv(directory, python, env)
        if args.browser:
            (root / ".runtime" / "browsers").mkdir(parents=True, exist_ok=True)
        for command in commands:
            print(display_command(command), flush=True)
            subprocess.run(command, cwd=root, env=env, check=True)
    except (OSError, SetupError, subprocess.SubprocessError) as exc:
        print(f"ERROR: Installation did not complete: {exc}", file=sys.stderr)
        print("No existing environment was deleted. Fix the error and rerun; do not treat this as successful setup.", file=sys.stderr)
        return 1
    print("Dependencies installed and pip check passed. No login, ASR model or scheduler was created.")
    print(f"Use this interpreter for the skill's scripts: {python}")
    if not args.browser and (args.douyin or args.browser):
        print("If Chrome/Edge is unavailable, rerun setup with --browser to download local Chromium.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
