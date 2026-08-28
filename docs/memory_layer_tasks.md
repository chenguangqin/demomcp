# Memory Layer 实施任务清单

基于 `memory_layer_design.md` 的设计，按依赖顺序拆分为 6 个任务。

---

## Task 1: Groundtruth 存储层

**文件：** `memory_store.py`（新建）

**实现内容：**
- `generate_session_id()` — 启动时生成 `session_YYYYMMDDTHHMMSS` 格式 ID
- `append_turn(session_id, turn_index, user_msg, assistant_msg, tool_calls, skills_activated, has_error)` — 追加一行到 `groundtruth/history.jsonl`
- `mark_turn_hints(session_id, turn_index, categories)` — 在最近写入的 turn 上追加 `memory_hints` 字段（需读取最后一行验证 turn_id 匹配后原地更新）
- `read_turns(since_timestamp=None)` — 逐行读取 history.jsonl，可选按时间过滤，返回 turn 列表
- 自动创建 `groundtruth/` 目录

**测试用例（`tests/test_memory_store_groundtruth.py`）：**

```python
def test_append_turn_creates_file_and_writes_record():
    """首次 append 应创建 groundtruth/history.jsonl 并写入一行有效 JSON"""

def test_append_turn_dedup_same_turn_id():
    """连续两次 append 相同 session_id + turn_index 只写入一行"""

def test_append_turn_multiple_turns_ordered():
    """追加多轮对话后，read_turns 返回按 turn_index 排序的列表"""

def test_mark_turn_hints_appends_categories():
    """mark 后重新读取该 turn，memory_hints 字段包含指定 categories"""

def test_mark_turn_hints_wrong_turn_id_no_op():
    """如果 turn_id 不匹配最后一行，mark 不修改文件"""

def test_read_turns_since_timestamp_filters():
    """写入 3 条不同时间的 turn，since 过滤后只返回符合条件的"""

def test_generate_session_id_format():
    """session_id 格式为 session_YYYYMMDDTHHMMSS"""
```

---

## Task 2: 记忆中间层（Memory Index CRUD）

**文件：** `memory_store.py`（续）

**实现内容：**
- `MemoryEntry` dataclass — 对应 index.jsonl 的一行
- `load_index()` — 读取 `memory/index.jsonl` 返回 `list[MemoryEntry]`
- `save_index(entries)` — 全量覆写 index.jsonl
- `add_memory(category, content, source_turns)` — 新增一条 active 记忆，自动分配 memory_id
- `confirm_memory(memory_id, source_turn)` — 更新 `last_confirmed_at` 和追加 `source_turns`
- `supersede_memory(memory_id, superseded_by)` — 将条目标记为 superseded
- `forget_by_keyword(keyword)` — 关键词匹配 active 条目，标记 superseded，返回数量
- `get_active_memories(category=None)` — 返回 active 条目列表
- 自动创建 `memory/` 目录

**测试用例（`tests/test_memory_store_index.py`）：**

```python
def test_add_memory_assigns_incremental_id():
    """连续添加两条记忆，memory_id 递增"""

def test_add_memory_sets_active_status():
    """新增记忆 status 为 active"""

def test_confirm_memory_updates_timestamp_and_sources():
    """confirm 后 last_confirmed_at 更新，source_turns 追加"""

def test_supersede_memory_changes_status():
    """supersede 后 status 变为 superseded，superseded_by 被设置"""

def test_forget_by_keyword_matches_content():
    """forget 按关键词匹配 content 字段中的文本"""

def test_forget_by_keyword_only_affects_active():
    """已经 superseded 的条目不被 forget 重复处理"""

def test_get_active_memories_filters_by_category():
    """按 category 过滤只返回对应类别的 active 条目"""

def test_load_save_roundtrip():
    """save 后 load 数据一致"""
```

---

## Task 3: Markdown 渲染器

**文件：** `memory_store.py`（续）

**实现内容：**
- `render_markdown()` — 从 index 读取 active 条目，按 category 渲染三个 markdown 文件
- `render_lessons_learned(entries)` — lesson_learned 条目渲染为带上下文的格式
- `render_user_preferences(entries)` — user_preference 条目按 group 分组渲染
- `render_business_rules(entries)` — business_rule 条目按 group 分组渲染

**测试用例（`tests/test_memory_render.py`）：**

```python
def test_render_lessons_learned_structure():
    """渲染结果包含二级标题、错误做法、正确做法、触发场景、根因"""

def test_render_user_preferences_grouped():
    """同 group 的偏好条目渲染在同一个二级标题下"""

def test_render_business_rules_grouped():
    """同 group 的规则条目渲染在同一个二级标题下"""

def test_render_markdown_creates_three_files():
    """render_markdown 生成 user_preferences.md, lessons_learned.md, business_rules.md"""

def test_render_skips_non_active_entries():
    """stale 和 superseded 条目不出现在渲染结果中"""

def test_render_empty_index_produces_empty_files():
    """空 index 时生成的 markdown 只有标题行"""

def test_render_lessons_no_metadata_leak():
    """渲染结果不含 memory_id、timestamp 等元数据"""
```

---

## Task 4: 提取 Pipeline + 遗忘策略

**文件：** `extract_memory.py`（新建）

**实现内容：**
- `run_extraction(since_timestamp=None)` — 入口函数，执行完整提取+遗忘+渲染流程
- `extract_user_preferences(turns)` — 从 turns 中提取用户偏好候选
- `extract_lessons_learned(turns)` — 从 turns 中提取犯错经验候选
- `extract_business_rules(turns)` — 从 turns 中提取业务规则候选
- `deduplicate_and_merge(candidates, existing)` — 用 LLM 判断重复/冲突/全新
- `apply_staleness_decay(days=30)` — 时间衰减策略
- `apply_capacity_eviction(max_per_category=50)` — 容量淘汰策略
- `apply_merge_compress(threshold=40)` — 合并压缩策略
- `get_last_extraction_timestamp()` / `set_last_extraction_timestamp()` — 增量提取的游标管理

**测试用例（`tests/test_extract_memory.py`）：**

```python
def test_extract_user_preferences_returns_structured_content():
    """提取结果包含 group 和 rule 字段"""

def test_extract_lessons_learned_returns_structured_content():
    """提取结果包含 title, wrong, correct, trigger, root_cause 字段"""

def test_extract_business_rules_returns_structured_content():
    """提取结果包含 group 和 rule 字段"""

def test_deduplicate_identifies_duplicate():
    """候选与已有条目语义相同时，返回 duplicate 判定"""

def test_deduplicate_identifies_conflict():
    """候选与已有条目语义冲突时，返回 conflict 判定"""

def test_apply_staleness_decay_marks_old_entries():
    """last_confirmed_at 超过 30 天的 active 条目变为 stale"""

def test_apply_staleness_decay_preserves_recent():
    """last_confirmed_at 在 30 天内的条目保持 active"""

def test_apply_capacity_eviction_removes_excess():
    """超过容量上限时淘汰最旧的条目"""

def test_run_extraction_incremental():
    """第二次 run_extraction 只处理上次之后的新 turns"""

def test_run_extraction_renders_markdown_at_end():
    """run_extraction 完成后 markdown 文件已更新"""
```

注意：涉及 LLM 调用的测试，使用 mock 替代实际 API 调用。定义 `EXTRACTION_PROMPTS` 常量供 mock 验证 prompt 格式。

---

## Task 5: Agent 集成

**文件：** `agent.py`（修改）

**实现内容：**
- `load_memory()` — 读取 memory/*.md 拼接到 system prompt
- 修改 `main()` 将 memory 注入 system prompt
- 生成 `session_id`，维护 `turn_index` 计数器
- 每次 agent 回复后调用 `append_turn`（在 `run_repl` 循环中）
- 注册 `mark_for_memory` 工具
- 注册 `forget_memory` 工具
- 添加 REPL 命令 `/forget <keyword>`
- 添加 REPL 命令 `/extract`
- 在 REPL 退出路径调用 `on_session_end`（运行提取 pipeline）
- 修改 `BASE_SYSTEM_PROMPT` 增加 mark_for_memory 引导

**测试用例（`tests/test_agent_memory_integration.py`）：**

```python
def test_load_memory_returns_empty_when_no_files():
    """memory/ 目录不存在时返回空字符串"""

def test_load_memory_concatenates_md_files():
    """存在多个 md 文件时拼接为完整内容"""

def test_system_prompt_includes_memory():
    """构建 agent 后 system_prompt 包含 memory 内容"""

def test_repl_forget_command_calls_forget_by_keyword():
    """输入 /forget xxx 后调用 forget_by_keyword('xxx')"""

def test_repl_extract_command_calls_run_extraction():
    """输入 /extract 后调用 run_extraction()"""

def test_turn_appended_after_agent_reply(monkeypatch):
    """agent 回复后 append_turn 被调用一次，参数正确"""

def test_session_end_triggers_extraction(monkeypatch):
    """REPL 退出时 on_session_end 被调用"""
```

---

## Task 6: Extract Memory Skill + 端到端验证

**文件：** `skills/extract-memory/SKILL.md`（新建）

**Skill 内容：**
- name: `extract-memory`
- description: 当用户要求"提取记忆"、"总结经验"、"更新记忆"时触发
- 指导 agent 调用 `extract_memory` 工具并汇报结果

**工具注册：**
- 在 `agent.py` 中注册 `extract_memory` tool（调用 `run_extraction` 并返回摘要）

**测试用例（`tests/test_end_to_end_memory.py`）：**

```python
def test_full_cycle_append_extract_load(tmp_path, monkeypatch):
    """
    端到端流程：
    1. append 多轮对话到 groundtruth
    2. 运行 run_extraction（mock LLM）
    3. 验证 index.jsonl 有新条目
    4. 验证 markdown 文件已渲染
    5. load_memory 返回非空内容
    """

def test_full_cycle_forget_updates_markdown(tmp_path, monkeypatch):
    """
    遗忘流程：
    1. 预填 index 和 markdown
    2. 调用 forget_by_keyword
    3. 验证 index 条目状态变为 superseded
    4. 验证 markdown 中不再包含该条目
    """

def test_full_cycle_dedup_no_duplicate(tmp_path, monkeypatch):
    """
    去重流程：
    1. 预填 index 中有一条 active 记忆
    2. 运行 extraction，LLM mock 返回语义相同的候选
    3. 验证 index 中无新条目，原条目 last_confirmed_at 已更新
    """

def test_skill_file_valid():
    """skills/extract-memory/SKILL.md 可被 Skill.from_file 正确解析"""
```

---

## 实施顺序

```
Task 1 → Task 2 → Task 3 → Task 4 → Task 5 → Task 6
  │         │         │         │         │         │
  └─ 无依赖  └─ 依赖1   └─ 依赖2   └─ 依赖1,2,3 └─ 依赖1~4  └─ 依赖1~5
```

每个 Task 完成后运行 `uv run pytest tests/test_<对应模块>.py -v` 确保全部通过再进入下一个。
