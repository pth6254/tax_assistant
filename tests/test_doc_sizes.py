"""The AI working documents are read at the start of every session, so they must stay short.

When a limit fails, do not raise it: rewrite "현재 인계" down to what is still open, and move the oldest
dated records into docs/ai/archive/ (see AGENTS.md "문서 역할과 작성 형식").
"""
from pathlib import Path

AI_DOCS = Path(__file__).resolve().parents[1] / "docs" / "ai"
CURRENT_HANDOFF_MAX = 60
HANDOFF_MAX = 300
STATUS_MAX = 600


def _lines(name):
    return (AI_DOCS / name).read_text(encoding="utf-8").splitlines()


def test_current_handoff_stays_short():
    lines = _lines("HANDOFF.md")
    start = next(i for i, line in enumerate(lines) if line.startswith("## 현재 인계"))
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    assert end - start <= CURRENT_HANDOFF_MAX, (
        f'"현재 인계" is {end - start} lines; rewrite it to what is still open (max {CURRENT_HANDOFF_MAX})')


def test_handoff_moves_old_sessions_to_archive():
    assert len(_lines("HANDOFF.md")) <= HANDOFF_MAX, "move the oldest session records to docs/ai/archive/"


def test_current_status_moves_old_records_to_archive():
    assert len(_lines("CURRENT_STATUS.md")) <= STATUS_MAX, "move superseded dated records to docs/ai/archive/"


def test_only_one_current_handoff():
    assert sum(line.startswith("## 현재 인계") for line in _lines("HANDOFF.md")) == 1
