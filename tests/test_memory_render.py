from __future__ import annotations

import pytest

from memory_store import (
    MEMORY_DIR,
    INDEX_FILE,
    MemoryEntry,
    add_memory,
    render_business_rules,
    render_lessons_learned,
    render_markdown,
    render_user_preferences,
    supersede_memory,
)


@pytest.fixture(autouse=True)
def isolate_memory(tmp_path, monkeypatch):
    mem_dir = tmp_path / "memory"
    index = mem_dir / "index.jsonl"
    monkeypatch.setattr("memory_store.MEMORY_DIR", mem_dir)
    monkeypatch.setattr("memory_store.INDEX_FILE", index)
    yield mem_dir, index


class TestRenderLessonsLearned:
    def test_structure(self, isolate_memory):
        add_memory(
            "lesson_learned",
            {
                "title": "OR而非AND",
                "wrong": "用 AND 条件",
                "correct": "用 OR 条件",
                "trigger": "查高风险用户时",
                "root_cause": "误解需求",
            },
            ["t1"],
        )
        entries = [e for e in __import__("memory_store").load_index() if e.category == "lesson_learned"]
        md = render_lessons_learned(entries)
        assert "## 1. OR而非AND" in md
        assert "- **错误做法：** 用 AND 条件" in md
        assert "- **正确做法：** 用 OR 条件" in md
        assert "- **触发场景：** 查高风险用户时" in md
        assert "- **根因：** 误解需求" in md

    def test_no_metadata_leak(self, isolate_memory):
        add_memory(
            "lesson_learned",
            {
                "title": "测试",
                "wrong": "w",
                "correct": "c",
                "trigger": "t",
                "root_cause": "r",
            },
            ["t1"],
        )
        from memory_store import load_index
        entries = [e for e in load_index() if e.category == "lesson_learned"]
        md = render_lessons_learned(entries)
        assert "memory_id" not in md
        assert "mem_001" not in md
        assert "created_at" not in md
        assert "source_turns" not in md


class TestRenderUserPreferences:
    def test_grouped(self, isolate_memory):
        add_memory("user_preference", {"group": "输出格式", "rule": "百分比展示"}, ["t1"])
        add_memory("user_preference", {"group": "输出格式", "rule": "表格优先"}, ["t2"])
        add_memory("user_preference", {"group": "交互风格", "rule": "简洁回答"}, ["t3"])

        from memory_store import get_active_memories
        entries = get_active_memories("user_preference")
        md = render_user_preferences(entries)
        assert "## 输出格式" in md
        assert "- 百分比展示" in md
        assert "- 表格优先" in md
        assert "## 交互风格" in md
        assert "- 简洁回答" in md


class TestRenderBusinessRules:
    def test_grouped(self, isolate_memory):
        add_memory("business_rule", {"group": "指标口径", "rule": "退款不计入总额"}, ["t1"])
        add_memory("business_rule", {"group": "数据约束", "rule": "fraud_flag无空值"}, ["t2"])

        from memory_store import get_active_memories
        entries = get_active_memories("business_rule")
        md = render_business_rules(entries)
        assert "## 指标口径" in md
        assert "- 退款不计入总额" in md
        assert "## 数据约束" in md
        assert "- fraud_flag无空值" in md


class TestRenderMarkdown:
    def test_creates_three_files(self, isolate_memory):
        mem_dir, _ = isolate_memory
        add_memory("user_preference", {"group": "g", "rule": "r"}, ["t1"])
        add_memory("lesson_learned", {"title": "t", "wrong": "w", "correct": "c", "trigger": "tr", "root_cause": "rc"}, ["t2"])
        add_memory("business_rule", {"group": "g", "rule": "r"}, ["t3"])

        render_markdown()

        assert (mem_dir / "user_preferences.md").exists()
        assert (mem_dir / "lessons_learned.md").exists()
        assert (mem_dir / "business_rules.md").exists()

    def test_skips_non_active_entries(self, isolate_memory):
        mem_dir, _ = isolate_memory
        add_memory("user_preference", {"group": "g", "rule": "should_appear"}, ["t1"])
        add_memory("user_preference", {"group": "g", "rule": "should_disappear"}, ["t2"])
        supersede_memory("mem_002", "mem_001")

        render_markdown()

        content = (mem_dir / "user_preferences.md").read_text()
        assert "should_appear" in content
        assert "should_disappear" not in content

    def test_empty_index_produces_header_only(self, isolate_memory):
        mem_dir, _ = isolate_memory
        render_markdown()

        content = (mem_dir / "lessons_learned.md").read_text()
        assert "# 经验教训" in content
        lines = [l for l in content.strip().splitlines() if l.strip()]
        assert len(lines) == 1
