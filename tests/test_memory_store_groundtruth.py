from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from memory_store import (
    GROUNDTRUTH_DIR,
    HISTORY_FILE,
    append_turn,
    generate_session_id,
    mark_turn_hints,
    read_turns,
)


@pytest.fixture(autouse=True)
def isolate_groundtruth(tmp_path, monkeypatch):
    gt_dir = tmp_path / "groundtruth"
    history = gt_dir / "history.jsonl"
    monkeypatch.setattr("memory_store.GROUNDTRUTH_DIR", gt_dir)
    monkeypatch.setattr("memory_store.HISTORY_FILE", history)
    yield gt_dir, history


class TestAppendTurn:
    def test_creates_file_and_writes_record(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        turn_id = append_turn(
            session_id="session_20260828T100000",
            turn_index=1,
            user_message="hello",
            assistant_message="hi there",
        )
        assert history.exists()
        lines = history.read_text().splitlines()
        assert len(lines) == 1
        record = json.loads(lines[0])
        assert record["turn_id"] == "session_20260828T100000_turn_001"
        assert record["user_message"] == "hello"
        assert record["assistant_message"] == "hi there"
        assert record["turn_index"] == 1
        assert record["has_error"] is False
        assert turn_id == "session_20260828T100000_turn_001"

    def test_dedup_same_turn_id(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        append_turn("sess1", 1, "hello", "hi")
        append_turn("sess1", 1, "hello", "hi again")
        lines = history.read_text().splitlines()
        assert len(lines) == 1

    def test_multiple_turns_ordered(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        append_turn("sess1", 1, "q1", "a1")
        append_turn("sess1", 2, "q2", "a2")
        append_turn("sess1", 3, "q3", "a3")
        turns = read_turns()
        assert len(turns) == 3
        assert [t["turn_index"] for t in turns] == [1, 2, 3]

    def test_preserves_tool_calls_and_skills(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        tools = [{"tool": "query_data", "input": {"sql": "SELECT 1"}, "output": "ok"}]
        append_turn("sess1", 1, "q", "a", tool_calls=tools, skills_activated=["verify-metrics"])
        record = json.loads(history.read_text().splitlines()[0])
        assert record["tool_calls"] == tools
        assert record["skills_activated"] == ["verify-metrics"]


class TestMarkTurnHints:
    def test_appends_categories(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        append_turn("sess1", 1, "q", "a")
        result = mark_turn_hints("sess1", 1, ["lesson_learned", "business_rule"])
        assert result is True
        turns = read_turns()
        assert turns[0]["memory_hints"] == ["lesson_learned", "business_rule"]

    def test_wrong_turn_id_no_op(self, isolate_groundtruth):
        gt_dir, history = isolate_groundtruth
        append_turn("sess1", 1, "q", "a")
        result = mark_turn_hints("sess1", 99, ["user_preference"])
        assert result is False
        turns = read_turns()
        assert "memory_hints" not in turns[0]


class TestReadTurns:
    def test_since_timestamp_filters(self, isolate_groundtruth, monkeypatch):
        gt_dir, history = isolate_groundtruth
        # Write records with explicit timestamps
        records = [
            {"turn_id": "s_turn_001", "session_id": "s", "timestamp": "2026-08-01T00:00:00", "turn_index": 1,
             "user_message": "old", "assistant_message": "old_a", "tool_calls": [], "skills_activated": [], "has_error": False},
            {"turn_id": "s_turn_002", "session_id": "s", "timestamp": "2026-08-15T00:00:00", "turn_index": 2,
             "user_message": "mid", "assistant_message": "mid_a", "tool_calls": [], "skills_activated": [], "has_error": False},
            {"turn_id": "s_turn_003", "session_id": "s", "timestamp": "2026-08-28T00:00:00", "turn_index": 3,
             "user_message": "new", "assistant_message": "new_a", "tool_calls": [], "skills_activated": [], "has_error": False},
        ]
        gt_dir.mkdir(parents=True, exist_ok=True)
        with open(history, "w", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

        result = read_turns(since_timestamp="2026-08-10T00:00:00")
        assert len(result) == 2
        assert result[0]["user_message"] == "mid"
        assert result[1]["user_message"] == "new"

    def test_empty_file_returns_empty(self, isolate_groundtruth):
        turns = read_turns()
        assert turns == []


class TestGenerateSessionId:
    def test_format(self):
        sid = generate_session_id()
        assert sid.startswith("session_")
        # session_YYYYMMDDTHHMMSS
        assert re.match(r"^session_\d{8}T\d{6}$", sid)
