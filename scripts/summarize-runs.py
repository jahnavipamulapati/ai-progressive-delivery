"""Summarise saved live bad-release runs: median and range for each step.

Reads every *-timeline.txt in a folder (default chaos/runs) as written by
scripts/live-bad-release.sh and prints a markdown table. Numbers come only from
those files, so the results document can be re-checked at any time.
"""
import re
import statistics
import sys
from pathlib import Path

STEPS = [
    ("Argo CD synced the bad release", "synced"),
    ("Canary started", "canary started"),
    ("Canary analysis aborted the rollout", "ABORTED"),
    ("Alert pending", "SampleAppCanaryAborted is pending"),
    ("Alert firing", "SampleAppCanaryAborted is firing"),
    ("Agent received the alert and finished its diagnosis", "diagnosis completed"),
]
RECOVERY = [
    ("After revert: rollout Healthy again", "rollout Healthy"),
    ("After revert: alert cleared", "SampleAppCanaryAborted cleared"),
]
FORWARD = re.compile(r"^\+\s*(\d+)s\s+(.*)$")
BACK = re.compile(r"^recovery \+\s*(\d+)s\s+(.*)$")


def parse(path: Path) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    forward, recovery = [], []
    for line in path.read_text().splitlines():
        if match := BACK.match(line):
            recovery.append((int(match.group(1)), match.group(2)))
        elif match := FORWARD.match(line):
            forward.append((int(match.group(1)), match.group(2)))
    return forward, recovery


def pick(rows: list[tuple[int, str]], needle: str) -> int | None:
    return next((seconds for seconds, text in rows if needle in text), None)


def fmt(value: float) -> str:
    return f"{value:g}"


def summarise(folder: Path) -> str:
    runs = [parse(p) for p in sorted(folder.glob("*-timeline.txt"))]
    lines = [f"Runs found: {len(runs)}", "", "| Step | Runs | Median (s) | Range (s) |", "|---|---|---|---|"]
    for label, needle in STEPS:
        lines.append(row(label, [pick(f, needle) for f, _ in runs]))
    for label, needle in RECOVERY:
        lines.append(row(label, [pick(r, needle) for _, r in runs]))
    return "\n".join(lines)


def row(label: str, values: list[int | None]) -> str:
    found = [v for v in values if v is not None]
    if not found:
        return f"| {label} | 0 | n/a | n/a |"
    return f"| {label} | {len(found)} | {fmt(statistics.median(found))} | {min(found)}-{max(found)} |"


if __name__ == "__main__":
    print(summarise(Path(sys.argv[1] if len(sys.argv) > 1 else "chaos/runs")))
