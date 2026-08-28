from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory_store import (
    INDEX_FILE,
    MEMORY_DIR,
    MemoryEntry,
    add_memory,
    confirm_memory,
    forget_by_keyword,
    get_active_memories,
    load_index,
    save_index,
    supersede_memory,
)


@pytest.fixture(autouse=True)
def isolate_memory(tmp_path, monkeypatch):
    mem_dir = tmp_path / "memory"
    index = mem_dir / "index.jsonl"
    monkeypatch.setattr("memory_store.MEMORY_DIR", mem_dir)
    monkeypatch.setattr("memory_store.INDEX_FILE", index)
    yield mem_dir, index


class TestAddMemory:
    def test_assigns_incremental_id(self, isolate_memory):
        e1 = add_memory("user_preference", {"group": "格式", "rule": "rule1"}, ["t1"])
        e2 = add_memory("user_preference", {"group": "格式", "rule": "rule2"}, ["t2"])
        assert e1.memory_id == "mem_001"
        assert e2.memory_id == "mem_002"

    def test_sets_active_status(self, isolate_memory):
        e = add_memory("business_rule", {"group": "口径", "rule": "r1"}, ["t1"])
        assert e.status == "active"


class TestConfirmMemory:
    def test_updates_timestamp_and_sources(self, isolate_memory):
        e = add_memory("user_preference", {"group": "g", "rule": "r"}, ["turn_001"])
        original_ts = e.last_confirmed_at

        result = confirm_memory("mem_001", "turn_005")
        assert result is True

        entries = load_index()
        updated = entries[0]
        assert updated.last_confirmed_at >= original_ts
        assert "turn_005" in updated.source_turns
        assert "turn_001" in updated.source_turns


class TestSupersedeMemory:
    def test_changes_status(self, isolate_memory):
        add_memory("business_rule", {"group": "g", "rule": "old rule"}, ["t1"])
        add_memory("business_rule", {"group": "g", "rule": "new rule"}, ["t2"])

        result = supersede_memory("mem_001", "mem_002")
        assert result is True

        entries = load_index()
        assert entries[0].status == "superseded"
        assert entries[0].superseded_by == "mem_002"


class TestForgetByKeyword:
    def test_matches_content(self, isolate_memory):
        add_memory("user_preference", {"group": "格式", "rule": "百分比展示"}, ["t1"])
        add_memory("user_preference", {"group": "格式", "rule": "表格输出"}, ["t2"])

        count = forget_by_keyword("百分比")
        assert count == 1

        entries = load_index()
        assert entries[0].status == "superseded"
        assert entries[1].status == "active"

    def test_only_affects_active(self, isolate_memory):
        add_memory("user_preference", {"group": "g", "rule": "百分比"}, ["t1"])
        supersede_memory("mem_001", "mem_002")

        count = forget_by_keyword("百分比")
        assert count == 0


class TestGetActiveMemories:
    def test_filters_by_category(self, isolate_memory):
        add_memory("user_preference", {"group": "g", "rule": "r1"}, ["t1"])
        add_memory("business_rule", {"group": "g", "rule": "r2"}, ["t2"])
        add_memory("user_preference", {"group": "g", "rule": "r3"}, ["t3"])

        prefs = get_active_memories("user_preference")
        assert len(prefs) == 2
        rules = get_active_memories("business_rule")
        assert len(rules) == 1

    def test_excludes_non_active(self, isolate_memory):
        add_memory("user_preference", {"group": "g", "rule": "r1"}, ["t1"])
        supersede_memory("mem_001", "mem_002")

        result = get_active_memories("user_preference")
        assert len(result) == 0


class TestLoadSaveRoundtrip:
    def test_roundtrip(self, isolate_memory):
        add_memory("lesson_learned", {"title": "t", "wrong": "w", "correct": "c", "trigger": "tr", "root_cause": "rc"}, ["t1"])
        add_memory("user_preference", {"group": "g", "rule": "r"}, ["t2"])

        entries = load_index()
        assert len(entries) == 2
        assert entries[0].category == "lesson_learned"
        assert entries[1].category == "user_preference"
        assert entries[0].content["title"] == "t"
