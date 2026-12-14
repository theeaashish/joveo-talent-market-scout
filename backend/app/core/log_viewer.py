"""Lightweight colorized viewer for persistent plain-text backend log files."""

import argparse
import os
import re
import sys
import time
from collections import deque
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from app.core.logging import (
    ANSI_DIM,
    ANSI_RESET,
    LEVEL_COLORS,
    http_status_color,
    resolve_message_color,
)

_STATUS_CODE_RE = re.compile(r"\bstatus_code=(\d{3})\b")
_OUTCOME_RE = re.compile(r"\boutcome=([^\s]+)")
_SUCCESS_RE = re.compile(r"\bsuccess=(True|true)\b")


def colorize_line(line: str, *, colors: bool = True) -> str:
    """Colorize one formatted log line while preserving traceback continuation lines."""
    raw = line.rstrip("\r\n")
    if not colors or not raw:
        return raw

    parts = raw.split(" | ", 5)
    if len(parts) < 5 or parts[2] not in LEVEL_COLORS:
        return raw

    correlation_id, timestamp, level, callsite, message = parts[:5]
    context = parts[5] if len(parts) == 6 else None

    status_match = _STATUS_CODE_RE.search(context) if context else None
    status_code = int(status_match.group(1)) if status_match else None
    outcome_match = _OUTCOME_RE.search(context) if context else None
    outcome = outcome_match.group(1).strip("'\"") if outcome_match else None
    success = bool(_SUCCESS_RE.search(context)) if context else False

    level_color = LEVEL_COLORS.get(level, "")
    message_color = resolve_message_color(
        level, status_code=status_code, outcome=outcome, success=success
    )

    styled_correlation = (
        f"{ANSI_DIM}{correlation_id}{ANSI_RESET}" if correlation_id == "SYSTEM" else correlation_id
    )
    styled_timestamp = f"{ANSI_DIM}{timestamp}{ANSI_RESET}"
    styled_level = f"{level_color}{level}{ANSI_RESET}" if level_color else level
    styled_callsite = f"{ANSI_DIM}{callsite}{ANSI_RESET}"
    styled_message = f"{message_color}{message}{ANSI_RESET}" if message_color else message

    styled_parts = [
        styled_correlation,
        styled_timestamp,
        styled_level,
        styled_callsite,
        styled_message,
    ]
    if context is not None:
        status_color = http_status_color(status_code)
        if status_color and status_match:
            context = _STATUS_CODE_RE.sub(
                f"{status_color}status_code={status_code}{ANSI_RESET}",
                context,
                count=1,
            )
        styled_parts.append(context)

    return " | ".join(styled_parts)


def _tail_lines(path: Path, count: int) -> tuple[list[str], int, tuple[int, int]]:
    """Read the last `count` lines (or all when `count <= 0`) with offset and file ID."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        stat = os.fstat(handle.fileno())
        lines = list(deque(handle, maxlen=count)) if count > 0 else handle.readlines()
        offset = handle.tell()
    return lines, offset, (stat.st_dev, stat.st_ino)


def follow_file(
    path: Path,
    *,
    lines: int = 100,
    follow: bool = False,
    colors: bool = True,
    output: TextIO = sys.stdout,
    poll_interval: float = 0.25,
) -> int:
    """Print and optionally follow a plain-text log file with rotation awareness."""
    while not path.exists():
        if not follow:
            print(f"Log file not found: {path}", file=sys.stderr)
            return 1
        time.sleep(poll_interval)

    initial, offset, file_id = _tail_lines(path, lines)
    for line in initial:
        output.write(colorize_line(line, colors=colors) + "\n")
    output.flush()

    if not follow:
        return 0

    while True:
        try:
            stat = path.stat()
        except FileNotFoundError:
            time.sleep(poll_interval)
            continue

        current_id = (stat.st_dev, stat.st_ino)
        if current_id != file_id or stat.st_size < offset:
            offset = 0
            file_id = current_id

        if stat.st_size > offset:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                for line in handle:
                    output.write(colorize_line(line, colors=colors) + "\n")
                offset = handle.tell()
            output.flush()

        time.sleep(poll_interval)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.core.log_viewer",
        description="Colorize and optionally follow plain-text backend logs.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        default="logs/app.log",
        help="Path to the plain-text log file, or '-' to read from stdin (default: logs/app.log).",
    )
    parser.add_argument(
        "-f",
        "--follow",
        action="store_true",
        help="Follow the log file as new lines are appended (rotation-safe).",
    )
    parser.add_argument(
        "-n",
        "--lines",
        type=int,
        default=None,
        help=(
            "Number of trailing lines to show initially "
            "(default: 100 with --follow, all otherwise)."
        ),
    )
    color_group = parser.add_mutually_exclusive_group()
    color_group.add_argument(
        "--color",
        action="store_true",
        help="Always emit ANSI color escape codes.",
    )
    color_group.add_argument(
        "--no-color",
        action="store_true",
        help="Disable ANSI color escape codes.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for colorized log viewing."""
    args = _parse_args(argv)
    if args.color:
        colors = True
    elif args.no_color:
        colors = False
    else:
        colors = sys.stdout.isatty() and not os.environ.get("NO_COLOR")

    if args.path == "-":
        try:
            for line in sys.stdin:
                sys.stdout.write(colorize_line(line, colors=colors) + "\n")
            sys.stdout.flush()
        except KeyboardInterrupt:
            return 0
        return 0

    initial_lines = args.lines if args.lines is not None else (100 if args.follow else 0)
    try:
        return follow_file(
            Path(args.path),
            lines=initial_lines,
            follow=args.follow,
            colors=colors,
        )
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
