"""The exit handle ids the editors draw (frontend) must be the ones the engines follow (backend).

This reads source text, so it is deliberately coarse: it compares the *families* of ids ("btn-N", "rule-N", ...), not the code around them.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FAMILY = r"(?:next|else|handoff|yes|no|(?:btn|rule|branch)-(?:\$?\{\w+\}))"


def normalize(raw: str) -> str:
    return re.sub(r"-\$?\{\w+\}", "-N", raw)


def backend_handles(name: str) -> set[str]:
    text = (ROOT / "backend" / "app" / name).read_text(encoding="utf-8")
    return {normalize(m) for m in re.findall(rf'f?"({FAMILY})"', text)}


def frontend_handles(path: str, function: str) -> set[str]:
    text = (ROOT / "frontend" / "src" / path).read_text(encoding="utf-8")
    start = text.index(f"export function {function}")
    body = text[start:text.index("\nexport ", start + 1)] if "\nexport " in text[start + 1:] else text[start:]
    return {normalize(m) for m in re.findall(rf'id: [`"]({FAMILY})[`"]', body)}


def test_flow_editor_handles_match_the_engine():
    front = frontend_handles("flow/nodeTypes.ts", "outHandles")
    assert front == {"next", "btn-N", "rule-N", "else", "branch-N", "handoff"}
    assert front == backend_handles("engine.py")


def test_journey_editor_handles_match_the_journey_runner():
    front = frontend_handles("journey/journeyTypes.ts", "jOutHandles")
    assert front == {"next", "yes", "no", "branch-N"}
    assert front == backend_handles("journeys.py")
