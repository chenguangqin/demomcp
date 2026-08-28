from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
GROUNDTRUTH_DIR = ROOT_DIR / "groundtruth"
MEMORY_DIR = ROOT_DIR / "memory"
HISTORY_FILE = GROUNDTRUTH_DIR / "history.jsonl"
INDEX_FILE = MEMORY_DIR / "index.jsonl"


def generate_session_id() -> str:
    now = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"session_{now}"


def _make_turn_id(session_id: str, turn_index: int) -> str:
    return f"{session_id}_turn_{turn_index:03d}"


def _read_last_line(filepath: Path) -> str | None:
    if not filepath.exists() or filepath.stat().st_size == 0:
        return None
    with open(filepath, "rb") as f:
        f.seek(0, os.SEEK_END)
        pos = f.tell()
        if pos == 0:
            return None
        pos -= 1
        # skip trailing newline
        if pos > 0:
            f.seek(pos)
            if f.read(1) == b"\n":
                pos -= 1
        # find start of last line
        while pos > 0:
            f.seek(pos)
            if f.read(1) == b"\n":
                break
            pos -= 1
        if pos > 0:
            f.seek(pos + 1)
        else:
            f.seek(0)
        return f.readline().decode("utf-8").strip()


def append_turn(
    session_id: str,
    turn_index: int,
    user_message: str,
    assistant_message: str,
    tool_calls: list[dict[str, Any]] | None = None,
    skills_activated: list[str] | None = None,
    has_error: bool = False,
) -> str:
    GROUNDTRUTH_DIR.mkdir(parents=True, exist_ok=True)

    turn_id = _make_turn_id(session_id, turn_index)

    last_line = _read_last_line(HISTORY_FILE)
    if last_line:
        try:
            last_record = json.loads(last_line)
            if last_record.get("turn_id") == turn_id:
                return turn_id
        except json.JSONDecodeError:
            pass

    record = {
        "turn_id": turn_id,
        "session_id": session_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "turn_index": turn_index,
        "user_message": user_message,
        "assistant_message": assistant_message,
        "tool_calls": tool_calls or [],
        "skills_activated": skills_activated or [],
        "has_error": has_error,
    }

    with open(HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    return turn_id


def mark_turn_hints(session_id: str, turn_index: int, categories: list[str]) -> bool:
    if not HISTORY_FILE.exists():
        return False

    turn_id = _make_turn_id(session_id, turn_index)

    last_line = _read_last_line(HISTORY_FILE)
    if not last_line:
        return False

    try:
        last_record = json.loads(last_line)
    except json.JSONDecodeError:
        return False

    if last_record.get("turn_id") != turn_id:
        return False

    last_record["memory_hints"] = categories

    lines = HISTORY_FILE.read_text(encoding="utf-8").splitlines()
    lines[-1] = json.dumps(last_record, ensure_ascii=False)
    HISTORY_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def read_turns(since_timestamp: str | None = None) -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []

    turns = []
    with open(HISTORY_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            if since_timestamp and record.get("timestamp", "") <= since_timestamp:
                continue
            turns.append(record)

    return turns


# ============================================================
# Memory Index (中间层)
# ============================================================


@dataclass
class MemoryEntry:
    memory_id: str
    category: str  # user_preference | lesson_learned | business_rule
    content: dict[str, Any]
    created_at: str
    last_confirmed_at: str
    source_turns: list[str] = field(default_factory=list)
    status: str = "active"  # active | stale | superseded
    superseded_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MemoryEntry:
        return cls(
            memory_id=data["memory_id"],
            category=data["category"],
            content=data["content"],
            created_at=data["created_at"],
            last_confirmed_at=data["last_confirmed_at"],
            source_turns=data.get("source_turns", []),
            status=data.get("status", "active"),
            superseded_by=data.get("superseded_by"),
        )


def load_index() -> list[MemoryEntry]:
    if not INDEX_FILE.exists():
        return []

    entries = []
    with open(INDEX_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
                entries.append(MemoryEntry.from_dict(data))
            except (json.JSONDecodeError, KeyError):
                continue
    return entries


def save_index(entries: list[MemoryEntry]) -> None:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)
    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        for entry in entries:
            f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")


def _next_memory_id(entries: list[MemoryEntry]) -> str:
    max_num = 0
    for e in entries:
        try:
            num = int(e.memory_id.replace("mem_", ""))
            if num > max_num:
                max_num = num
        except ValueError:
            continue
    return f"mem_{max_num + 1:03d}"


def add_memory(
    category: str,
    content: dict[str, Any],
    source_turns: list[str],
) -> MemoryEntry:
    entries = load_index()
    now = datetime.now(timezone.utc).isoformat()
    new_entry = MemoryEntry(
        memory_id=_next_memory_id(entries),
        category=category,
        content=content,
        created_at=now,
        last_confirmed_at=now,
        source_turns=source_turns,
        status="active",
        superseded_by=None,
    )
    entries.append(new_entry)
    save_index(entries)
    return new_entry


def confirm_memory(memory_id: str, source_turn: str) -> bool:
    entries = load_index()
    for entry in entries:
        if entry.memory_id == memory_id:
            entry.last_confirmed_at = datetime.now(timezone.utc).isoformat()
            if source_turn not in entry.source_turns:
                entry.source_turns.append(source_turn)
            save_index(entries)
            return True
    return False


def supersede_memory(memory_id: str, superseded_by: str) -> bool:
    entries = load_index()
    for entry in entries:
        if entry.memory_id == memory_id:
            entry.status = "superseded"
            entry.superseded_by = superseded_by
            save_index(entries)
            return True
    return False


def forget_by_keyword(keyword: str) -> int:
    entries = load_index()
    count = 0
    for entry in entries:
        if entry.status != "active":
            continue
        content_str = json.dumps(entry.content, ensure_ascii=False)
        if keyword in content_str:
            entry.status = "superseded"
            count += 1
    if count > 0:
        save_index(entries)
    return count


def get_active_memories(category: str | None = None) -> list[MemoryEntry]:
    entries = load_index()
    result = [e for e in entries if e.status == "active"]
    if category:
        result = [e for e in result if e.category == category]
    return result


# ============================================================
# Markdown 渲染器
# ============================================================


def render_lessons_learned(entries: list[MemoryEntry]) -> str:
    lines = ["# 经验教训", ""]
    for i, entry in enumerate(entries, 1):
        c = entry.content
        lines.append(f"## {i}. {c.get('title', '未知')}")
        lines.append("")
        lines.append(f"- **错误做法：** {c.get('wrong', '')}")
        lines.append(f"- **正确做法：** {c.get('correct', '')}")
        lines.append(f"- **触发场景：** {c.get('trigger', '')}")
        lines.append(f"- **根因：** {c.get('root_cause', '')}")
        lines.append("")
    return "\n".join(lines)


def render_user_preferences(entries: list[MemoryEntry]) -> str:
    lines = ["# 用户偏好", ""]
    groups: dict[str, list[str]] = {}
    for entry in entries:
        c = entry.content
        group = c.get("group", "其他")
        groups.setdefault(group, []).append(c.get("rule", ""))
    for group_name, rules in groups.items():
        lines.append(f"## {group_name}")
        for rule in rules:
            lines.append(f"- {rule}")
        lines.append("")
    return "\n".join(lines)


def render_business_rules(entries: list[MemoryEntry]) -> str:
    lines = ["# 业务规则", ""]
    groups: dict[str, list[str]] = {}
    for entry in entries:
        c = entry.content
        group = c.get("group", "其他")
        groups.setdefault(group, []).append(c.get("rule", ""))
    for group_name, rules in groups.items():
        lines.append(f"## {group_name}")
        for rule in rules:
            lines.append(f"- {rule}")
        lines.append("")
    return "\n".join(lines)


def render_markdown() -> None:
    MEMORY_DIR.mkdir(parents=True, exist_ok=True)

    lessons = get_active_memories("lesson_learned")
    prefs = get_active_memories("user_preference")
    rules = get_active_memories("business_rule")

    (MEMORY_DIR / "lessons_learned.md").write_text(
        render_lessons_learned(lessons), encoding="utf-8"
    )
    (MEMORY_DIR / "user_preferences.md").write_text(
        render_user_preferences(prefs), encoding="utf-8"
    )
    (MEMORY_DIR / "business_rules.md").write_text(
        render_business_rules(rules), encoding="utf-8"
    )
