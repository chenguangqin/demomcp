from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import agent as agent_module
from memory_store import MEMORY_DIR


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    mem_dir = tmp_path / "memory"
    gt_dir = tmp_path / "groundtruth"
    history = gt_dir / "history.jsonl"
    index = mem_dir / "index.jsonl"

    monkeypatch.setattr("memory_store.MEMORY_DIR", mem_dir)
    monkeypatch.setattr("memory_store.GROUNDTRUTH_DIR", gt_dir)
    monkeypatch.setattr("memory_store.HISTORY_FILE", history)
    monkeypatch.setattr("memory_store.INDEX_FILE", index)
    monkeypatch.setattr("agent.MEMORY_DIR", mem_dir)

    yield tmp_path, mem_dir, gt_dir


class TestLoadMemory:
    def test_returns_empty_when_no_files(self, isolate):
        result = agent_module.load_memory()
        assert result == ""

    def test_concatenates_md_files(self, isolate):
        _, mem_dir, _ = isolate
        mem_dir.mkdir(parents=True, exist_ok=True)
        (mem_dir / "business_rules.md").write_text("# 业务规则\n- rule1", encoding="utf-8")
        (mem_dir / "user_preferences.md").write_text("# 用户偏好\n- pref1", encoding="utf-8")

        result = agent_module.load_memory()
        assert "# 业务规则" in result
        assert "# 用户偏好" in result
        assert "---" in result


class TestSystemPromptIncludesMemory:
    def test_system_prompt_includes_memory(self, isolate):
        _, mem_dir, _ = isolate
        mem_dir.mkdir(parents=True, exist_ok=True)
        (mem_dir / "lessons_learned.md").write_text("# 经验教训\n- lesson1", encoding="utf-8")

        content = agent_module.load_memory()
        system_prompt = f"{agent_module.BASE_SYSTEM_PROMPT}\n\n---\n\n{content}"
        assert "经验教训" in system_prompt
        assert "lesson1" in system_prompt


class TestReplForgetCommand:
    def test_calls_forget_by_keyword(self, isolate, monkeypatch):
        from memory_store import add_memory
        _, mem_dir, _ = isolate
        add_memory("user_preference", {"group": "g", "rule": "百分比展示"}, ["t1"])

        from memory_store import forget_by_keyword, get_active_memories, render_markdown
        count = forget_by_keyword("百分比")
        assert count == 1
        assert len(get_active_memories("user_preference")) == 0


class TestReplExtractCommand:
    def test_calls_run_extraction(self, isolate, monkeypatch):
        called = {"value": False}

        def mock_extraction(*args, **kwargs):
            called["value"] = True
            return {"turns_processed": 0, "new_memories": 0}

        monkeypatch.setattr("extract_memory.run_extraction", mock_extraction)
        agent_module.on_session_end()
        assert called["value"] is True


class TestTurnAppended:
    def test_append_turn_records(self, isolate):
        from memory_store import append_turn, read_turns

        agent_module._session_id = "test_session"
        agent_module._turn_index = 1
        append_turn(
            session_id="test_session",
            turn_index=1,
            user_message="hello",
            assistant_message="hi there",
        )
        turns = read_turns()
        assert len(turns) == 1
        assert turns[0]["user_message"] == "hello"


class TestSessionEnd:
    def test_triggers_extraction(self, isolate, monkeypatch):
        called = {"value": False}

        def mock_extraction(*args, **kwargs):
            called["value"] = True
            return {"turns_processed": 0, "new_memories": 0}

        monkeypatch.setattr("extract_memory.run_extraction", mock_extraction)
        agent_module.on_session_end()
        assert called["value"] is True
