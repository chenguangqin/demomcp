from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any

from memory_store import (
    MEMORY_DIR,
    INDEX_FILE,
    add_memory,
    confirm_memory,
    get_active_memories,
    load_index,
    save_index,
    read_turns,
    render_markdown,
    supersede_memory,
)

ROOT_DIR = Path(__file__).resolve().parent
CURSOR_FILE = MEMORY_DIR / ".last_extraction"

EXTRACTION_PROMPTS = {
    "user_preference": (
        "从以下对话中提取用户的偏好和习惯。只记录可复用的模式，忽略一次性的具体需求。\n"
        "返回 JSON 数组，每个元素格式为：{\"group\": \"分组名\", \"rule\": \"偏好描述\"}\n"
        "如果没有可提取的偏好，返回空数组 []。\n\n"
    ),
    "lesson_learned": (
        "从以下对话中提取 AI 犯了什么错、正确做法是什么。\n"
        "返回 JSON 数组，每个元素格式为：{\"title\": \"标题\", \"wrong\": \"错误做法\", "
        "\"correct\": \"正确做法\", \"trigger\": \"触发场景\", \"root_cause\": \"根因\"}\n"
        "如果没有错误可提取，返回空数组 []。\n\n"
    ),
    "business_rule": (
        "从以下对话中提取业务规则和数据约束。只保留通用性规则，不保留一次性的分析结论。\n"
        "返回 JSON 数组，每个元素格式为：{\"group\": \"分组名\", \"rule\": \"规则描述\"}\n"
        "如果没有规则可提取，返回空数组 []。\n\n"
    ),
}

DEDUP_PROMPT = (
    "判断候选记忆条目与已有条目的关系。\n"
    "候选条目：{candidate}\n"
    "已有条目列表：{existing}\n\n"
    "对于每个候选，判断它与已有条目的关系并返回 JSON：\n"
    "{{\"verdict\": \"duplicate|conflict|new\", \"match_id\": \"mem_xxx 或 null\"}}\n"
    "- duplicate: 语义相同，无需新增\n"
    "- conflict: 语义冲突，新认知覆盖旧认知\n"
    "- new: 全新条目\n"
)


def get_last_extraction_timestamp() -> str | None:
    if not CURSOR_FILE.exists():
        return None
    return CURSOR_FILE.read_text(encoding="utf-8").strip() or None


def set_last_extraction_timestamp(ts: str) -> None:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    CURSOR_FILE.write_text(ts, encoding="utf-8")


def _format_turns_for_prompt(turns: list[dict[str, Any]]) -> str:
    lines = []
    for t in turns:
        lines.append(f"用户: {t['user_message']}")
        lines.append(f"AI: {t['assistant_message']}")
        if t.get("has_error"):
            lines.append("[此轮有错误/用户纠正]")
        lines.append("")
    return "\n".join(lines)


def extract_user_preferences(
    turns: list[dict[str, Any]], llm_call: Any = None
) -> list[dict[str, Any]]:
    if not turns:
        return []
    prompt = EXTRACTION_PROMPTS["user_preference"] + _format_turns_for_prompt(turns)
    if llm_call is None:
        return []
    response = llm_call(prompt)
    try:
        items = json.loads(response)
        return [item for item in items if "group" in item and "rule" in item]
    except (json.JSONDecodeError, TypeError):
        return []


def extract_lessons_learned(
    turns: list[dict[str, Any]], llm_call: Any = None
) -> list[dict[str, Any]]:
    if not turns:
        return []
    error_turns = [t for t in turns if t.get("has_error") or t.get("memory_hints")]
    if not error_turns:
        error_turns = turns
    prompt = EXTRACTION_PROMPTS["lesson_learned"] + _format_turns_for_prompt(error_turns)
    if llm_call is None:
        return []
    response = llm_call(prompt)
    try:
        items = json.loads(response)
        return [
            item
            for item in items
            if all(k in item for k in ("title", "wrong", "correct", "trigger", "root_cause"))
        ]
    except (json.JSONDecodeError, TypeError):
        return []


def extract_business_rules(
    turns: list[dict[str, Any]], llm_call: Any = None
) -> list[dict[str, Any]]:
    if not turns:
        return []
    prompt = EXTRACTION_PROMPTS["business_rule"] + _format_turns_for_prompt(turns)
    if llm_call is None:
        return []
    response = llm_call(prompt)
    try:
        items = json.loads(response)
        return [item for item in items if "group" in item and "rule" in item]
    except (json.JSONDecodeError, TypeError):
        return []


def deduplicate_and_merge(
    candidates: list[dict[str, Any]],
    category: str,
    source_turns: list[str],
    llm_call: Any = None,
) -> list[dict[str, str]]:
    existing = get_active_memories(category)
    results = []

    for candidate in candidates:
        if not existing or llm_call is None:
            entry = add_memory(category, candidate, source_turns)
            results.append({"verdict": "new", "memory_id": entry.memory_id})
            existing = get_active_memories(category)
            continue

        existing_summaries = json.dumps(
            [{"memory_id": e.memory_id, "content": e.content} for e in existing],
            ensure_ascii=False,
        )
        prompt = DEDUP_PROMPT.format(
            candidate=json.dumps(candidate, ensure_ascii=False),
            existing=existing_summaries,
        )
        response = llm_call(prompt)
        try:
            verdict_data = json.loads(response)
        except (json.JSONDecodeError, TypeError):
            entry = add_memory(category, candidate, source_turns)
            results.append({"verdict": "new", "memory_id": entry.memory_id})
            existing = get_active_memories(category)
            continue

        verdict = verdict_data.get("verdict", "new")
        match_id = verdict_data.get("match_id")

        if verdict == "duplicate" and match_id:
            confirm_memory(match_id, source_turns[0] if source_turns else "")
            results.append({"verdict": "duplicate", "memory_id": match_id})
        elif verdict == "conflict" and match_id:
            entry = add_memory(category, candidate, source_turns)
            supersede_memory(match_id, entry.memory_id)
            results.append({"verdict": "conflict", "memory_id": entry.memory_id})
            existing = get_active_memories(category)
        else:
            entry = add_memory(category, candidate, source_turns)
            results.append({"verdict": "new", "memory_id": entry.memory_id})
            existing = get_active_memories(category)

    return results


def apply_staleness_decay(days: int = 30) -> int:
    entries = load_index()
    threshold = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    count = 0
    for entry in entries:
        if entry.status == "active" and entry.last_confirmed_at < threshold:
            entry.status = "stale"
            count += 1
    if count > 0:
        save_index(entries)
    return count


def apply_capacity_eviction(max_per_category: int = 50) -> int:
    entries = load_index()
    count = 0

    for category in ("user_preference", "lesson_learned", "business_rule"):
        active = [e for e in entries if e.category == category and e.status == "active"]
        if len(active) <= max_per_category:
            continue
        active.sort(key=lambda e: e.last_confirmed_at)
        excess = len(active) - max_per_category
        for e in active[:excess]:
            e.status = "stale"
            count += 1

    if count > 0:
        save_index(entries)
    return count


def apply_merge_compress(threshold: int = 40, llm_call: Any = None) -> int:
    # Merge compress requires LLM; skip if not available
    if llm_call is None:
        return 0
    count = 0
    for category in ("user_preference", "lesson_learned", "business_rule"):
        active = get_active_memories(category)
        if len(active) < threshold:
            continue
        # Placeholder: in production, LLM would identify merge groups
        # For now, no-op
    return count


def run_extraction(llm_call: Any = None) -> dict[str, Any]:
    last_ts = get_last_extraction_timestamp()
    turns = read_turns(since_timestamp=last_ts)

    if not turns:
        render_markdown()
        return {"turns_processed": 0, "new_memories": 0}

    source_turn_ids = [t["turn_id"] for t in turns]

    prefs = extract_user_preferences(turns, llm_call)
    lessons = extract_lessons_learned(turns, llm_call)
    rules = extract_business_rules(turns, llm_call)

    results = []
    if prefs:
        results.extend(deduplicate_and_merge(prefs, "user_preference", source_turn_ids, llm_call))
    if lessons:
        results.extend(deduplicate_and_merge(lessons, "lesson_learned", source_turn_ids, llm_call))
    if rules:
        results.extend(deduplicate_and_merge(rules, "business_rule", source_turn_ids, llm_call))

    apply_staleness_decay()
    apply_capacity_eviction()
    apply_merge_compress(llm_call=llm_call)

    render_markdown()

    latest_ts = turns[-1].get("timestamp", "")
    if latest_ts:
        set_last_extraction_timestamp(latest_ts)

    new_count = sum(1 for r in results if r["verdict"] == "new")
    return {"turns_processed": len(turns), "new_memories": new_count}
