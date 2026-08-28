from __future__ import annotations

import json
from pathlib import Path

import pytest

from memory_store import (
    GROUNDTRUTH_DIR,
    HISTORY_FILE,
    INDEX_FILE,
    MEMORY_DIR,
    add_memory,
    append_turn,
    forget_by_keyword,
    get_active_memories,
    load_index,
    render_markdown,
)
from extract_memory import CURSOR_FILE, run_extraction
import agent as agent_module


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
    monkeypatch.setattr("agent.MEMORY_DIR", mem_dir)

    yield tmp_path, mem_dir


class TestFullCycleAppendExtractLoad:
    def test_end_to_end(self, isolate_all):
        tmp_path, mem_dir = isolate_all

        append_turn("s", 1, "我喜欢百分比格式", "好的", has_error=False)
        append_turn("s", 2, "不对，是OR条件", "抱歉已修正", has_error=True)
        append_turn("s", 3, "退款不计入总额", "了解", has_error=False)

        def mock_llm(prompt):
            if "判断候选记忆条目" in prompt:
                return json.dumps({"verdict": "new", "match_id": None})
            if "偏好" in prompt:
                return json.dumps([{"group": "输出格式", "rule": "百分比展示"}])
            if "业务规则" in prompt:
                return json.dumps([{"group": "指标口径", "rule": "退款不计入总额"}])
            if "犯了什么错" in prompt:
                return json.dumps([{
                    "title": "OR而非AND",
                    "wrong": "用AND",
                    "correct": "用OR",
                    "trigger": "高风险用户",
                    "root_cause": "误解",
                }])
            return json.dumps([])

        result = run_extraction(llm_call=mock_llm)
        assert result["turns_processed"] == 3
        assert result["new_memories"] == 3

        entries = load_index()
        assert len(entries) == 3

        assert (mem_dir / "user_preferences.md").exists()
        assert (mem_dir / "lessons_learned.md").exists()
        assert (mem_dir / "business_rules.md").exists()

        content = agent_module.load_memory()
        assert "百分比展示" in content
        assert "OR而非AND" in content
        assert "退款不计入总额" in content


class TestFullCycleForgetUpdatesMarkdown:
    def test_forget_updates(self, isolate_all):
        _, mem_dir = isolate_all

        add_memory("user_preference", {"group": "格式", "rule": "百分比展示"}, ["t1"])
        add_memory("user_preference", {"group": "格式", "rule": "表格优先"}, ["t2"])
        render_markdown()

        content_before = (mem_dir / "user_preferences.md").read_text()
        assert "百分比展示" in content_before

        forget_by_keyword("百分比")
        render_markdown()

        entries = load_index()
        assert entries[0].status == "superseded"
        assert entries[1].status == "active"

        content_after = (mem_dir / "user_preferences.md").read_text()
        assert "百分比展示" not in content_after
        assert "表格优先" in content_after


class TestFullCycleDedupNoDuplicate:
    def test_dedup(self, isolate_all):
        add_memory("user_preference", {"group": "格式", "rule": "百分比展示"}, ["t1"])

        append_turn("s", 1, "百分比格式", "好的")

        def mock_llm(prompt):
            if "判断候选记忆条目" in prompt:
                return json.dumps({"verdict": "duplicate", "match_id": "mem_001"})
            if "偏好" in prompt:
                return json.dumps([{"group": "格式", "rule": "百分比展示"}])
            return json.dumps([])

        result = run_extraction(llm_call=mock_llm)
        entries = load_index()
        assert len(entries) == 1
        assert entries[0].memory_id == "mem_001"


class TestSkillFileValid:
    def test_skill_file_exists_and_has_frontmatter(self):
        skill_path = Path(__file__).resolve().parent.parent / "skills" / "extract-memory" / "SKILL.md"
        assert skill_path.exists()
        content = skill_path.read_text(encoding="utf-8")
        assert "---" in content
        assert "name: extract-memory" in content
        assert "description:" in content
