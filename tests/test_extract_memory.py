from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

from memory_store import (
    GROUNDTRUTH_DIR,
    HISTORY_FILE,
    INDEX_FILE,
    MEMORY_DIR,
    add_memory,
    append_turn,
    load_index,
    save_index,
    MemoryEntry,
)
from extract_memory import (
    CURSOR_FILE,
    apply_capacity_eviction,
    apply_staleness_decay,
    deduplicate_and_merge,
    extract_business_rules,
    extract_lessons_learned,
    extract_user_preferences,
    get_last_extraction_timestamp,
    run_extraction,
    set_last_extraction_timestamp,
)


@pytest.fixture(autouse=True)
def isolate_all(tmp_path, monkeypatch):
    gt_dir = tmp_path / "groundtruth"
    history = gt_dir / "history.jsonl"
    mem_dir = tmp_path / "memory"
    index = mem_dir / "index.jsonl"
    cursor = mem_dir / ".last_extraction"

    monkeypatch.setattr("memory_store.GROUNDTRUTH_DIR", gt_dir)
    monkeypatch.setattr("memory_store.HISTORY_FILE", history)
    monkeypatch.setattr("memory_store.MEMORY_DIR", mem_dir)
    monkeypatch.setattr("memory_store.INDEX_FILE", index)
    monkeypatch.setattr("extract_memory.MEMORY_DIR", mem_dir)
    monkeypatch.setattr("extract_memory.CURSOR_FILE", cursor)
    monkeypatch.setattr("extract_memory.INDEX_FILE", index)

    yield tmp_path


def _make_turns():
    return [
        {
            "turn_id": "s_turn_001",
            "session_id": "s",
            "timestamp": "2026-08-28T10:00:00",
            "turn_index": 1,
            "user_message": "我喜欢百分比格式",
            "assistant_message": "好的，我会用百分比展示",
            "tool_calls": [],
            "skills_activated": [],
            "has_error": False,
        },
        {
            "turn_id": "s_turn_002",
            "session_id": "s",
            "timestamp": "2026-08-28T10:01:00",
            "turn_index": 2,
            "user_message": "不对，高风险用户是OR条件",
            "assistant_message": "抱歉，已修正为OR",
            "tool_calls": [],
            "skills_activated": [],
            "has_error": True,
        },
    ]


class TestExtractUserPreferences:
    def test_returns_structured_content(self, isolate_all):
        turns = _make_turns()
        mock_response = json.dumps([{"group": "输出格式", "rule": "百分比展示"}])
        result = extract_user_preferences(turns, llm_call=lambda _: mock_response)
        assert len(result) == 1
        assert result[0]["group"] == "输出格式"
        assert result[0]["rule"] == "百分比展示"

    def test_no_turns_returns_empty(self, isolate_all):
        result = extract_user_preferences([], llm_call=lambda _: "[]")
        assert result == []


class TestExtractLessonsLearned:
    def test_returns_structured_content(self, isolate_all):
        turns = _make_turns()
        mock_response = json.dumps([{
            "title": "OR而非AND",
            "wrong": "用AND",
            "correct": "用OR",
            "trigger": "查高风险用户",
            "root_cause": "误解需求",
        }])
        result = extract_lessons_learned(turns, llm_call=lambda _: mock_response)
        assert len(result) == 1
        assert result[0]["title"] == "OR而非AND"
        assert "wrong" in result[0]
        assert "correct" in result[0]
        assert "trigger" in result[0]
        assert "root_cause" in result[0]


class TestExtractBusinessRules:
    def test_returns_structured_content(self, isolate_all):
        turns = _make_turns()
        mock_response = json.dumps([{"group": "指标口径", "rule": "高风险用OR"}])
        result = extract_business_rules(turns, llm_call=lambda _: mock_response)
        assert len(result) == 1
        assert result[0]["group"] == "指标口径"
        assert result[0]["rule"] == "高风险用OR"


class TestDeduplicateAndMerge:
    def test_identifies_duplicate(self, isolate_all):
        add_memory("user_preference", {"group": "格式", "rule": "百分比展示"}, ["t1"])

        candidate = {"group": "格式", "rule": "百分比展示"}
        mock_response = json.dumps({"verdict": "duplicate", "match_id": "mem_001"})
        results = deduplicate_and_merge(
            [candidate], "user_preference", ["t2"], llm_call=lambda _: mock_response
        )
        assert results[0]["verdict"] == "duplicate"
        entries = load_index()
        assert len(entries) == 1

    def test_identifies_conflict(self, isolate_all):
        add_memory("business_rule", {"group": "口径", "rule": "用AND条件"}, ["t1"])

        candidate = {"group": "口径", "rule": "用OR条件"}
        mock_response = json.dumps({"verdict": "conflict", "match_id": "mem_001"})
        results = deduplicate_and_merge(
            [candidate], "business_rule", ["t2"], llm_call=lambda _: mock_response
        )
        assert results[0]["verdict"] == "conflict"
        entries = load_index()
        assert entries[0].status == "superseded"
        assert entries[1].status == "active"


class TestApplyStalenessDecay:
    def test_marks_old_entries(self, isolate_all):
        entry = add_memory("user_preference", {"group": "g", "rule": "r"}, ["t1"])
        entries = load_index()
        old_time = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
        entries[0].last_confirmed_at = old_time
        save_index(entries)

        count = apply_staleness_decay(days=30)
        assert count == 1
        updated = load_index()
        assert updated[0].status == "stale"

    def test_preserves_recent(self, isolate_all):
        add_memory("user_preference", {"group": "g", "rule": "r"}, ["t1"])

        count = apply_staleness_decay(days=30)
        assert count == 0
        updated = load_index()
        assert updated[0].status == "active"


class TestApplyCapacityEviction:
    def test_removes_excess(self, isolate_all):
        for i in range(5):
            add_memory("user_preference", {"group": "g", "rule": f"r{i}"}, [f"t{i}"])

        count = apply_capacity_eviction(max_per_category=3)
        assert count == 2
        active = [e for e in load_index() if e.status == "active"]
        assert len(active) == 3


class TestRunExtraction:
    def test_incremental(self, isolate_all):
        append_turn("s", 1, "q1", "a1")
        append_turn("s", 2, "q2", "a2")

        def mock_llm(prompt):
            if "候选记忆条目" in prompt or "verdict" in prompt:
                return json.dumps({"verdict": "new", "match_id": None})
            return json.dumps([{"group": "格式", "rule": "rule1"}])

        result = run_extraction(llm_call=mock_llm)
        assert result["turns_processed"] == 2

        append_turn("s", 3, "q3", "a3")
        result2 = run_extraction(llm_call=mock_llm)
        assert result2["turns_processed"] == 1

    def test_renders_markdown_at_end(self, isolate_all):
        tmp_path = isolate_all
        mem_dir = tmp_path / "memory"

        append_turn("s", 1, "我要百分比", "好的")
        mock_response = json.dumps([{"group": "格式", "rule": "百分比"}])
        run_extraction(llm_call=lambda _: mock_response)

        assert (mem_dir / "user_preferences.md").exists()
        assert (mem_dir / "lessons_learned.md").exists()
        assert (mem_dir / "business_rules.md").exists()
