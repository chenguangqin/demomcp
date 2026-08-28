# Memory Layer Design Spec

## Context

当前 agent 的状态完全存在于内存中（`agent.messages` + `agent.state`），进程退出后一切丢失。用户需要一个持久化的长期记忆系统，能够从历史对话中提取有价值的知识，并在新 session 启动时自动加载，使 agent 越用越懂业务和用户。

## 架构概览

```
对话历史 (agent.messages)
    │
    ▼ [选择性保存]
groundtruth/          ← 结构化对话片段（JSON）
    │
    ▼ [三条抽取 pipeline]
memory/
├── user_preferences.md    ← 用户偏好
├── lessons_learned.md     ← AI 犯错经验
└── business_rules.md      ← 业务规则
    │
    ▼ [session 启动时加载到 system prompt]
Agent
```

## 模块设计

### 1. Groundtruth 存储层

**文件：** `groundtruth/history.jsonl`（单文件，append-only）

**设计原则：**
- 扁平结构，一个 JSONL 文件，每行一条记录
- 每次 AI 回复后自动追加，不做筛选，确保信息不丢失
- 通过 `turn_id` 去重，同一轮对话不会重复写入
- 不在写入时做总结或分类，保留原始信息供后续 pipeline 提取

**记录格式（每行一个 JSON 对象）：**

```json
{
  "turn_id": "session_20260828T103000_turn_003",
  "session_id": "session_20260828T103000",
  "timestamp": "2026-08-28T10:32:15",
  "turn_index": 3,
  "user_message": "高风险用户数有多少",
  "assistant_message": "根据 verify-metrics 的定义...",
  "tool_calls": [
    {"tool": "query_data", "input": {"sql": "SELECT COUNT(DISTINCT ...) ..."}, "output": "..."}
  ],
  "skills_activated": ["verify-metrics"],
  "has_error": false
}
```

**字段说明：**

| 字段 | 类型 | 用途 |
|------|------|------|
| `turn_id` | string | 全局唯一标识，用于去重（`{session_id}_turn_{index}`） |
| `session_id` | string | 当前进程的 session 标识（启动时生成） |
| `timestamp` | string | ISO 8601 时间戳 |
| `turn_index` | int | 本 session 内的对话轮次序号（从 1 开始） |
| `user_message` | string | 用户的原始输入 |
| `assistant_message` | string | AI 最终回复的文本内容 |
| `tool_calls` | list | 本轮调用的工具记录（tool 名、输入、输出摘要） |
| `skills_activated` | list | 本轮激活的 skill 名称 |
| `has_error` | bool | 本轮是否出现错误（tool 报错、用户纠正等） |

**去重机制：**
- 写入前检查文件末尾最后一行的 `turn_id`，如果与当前相同则跳过
- `turn_id` 由 `session_id` + `turn_index` 组成，同一轮不可能产生两次

**为什么用 JSONL：**
- Append-only 友好，不需要读取整个文件再写回
- 后续 pipeline 可以逐行流式读取，按 `session_id` 分组重建完整对话
- `turn_index` 保证对话顺序可还原
- 便于用 `timestamp` 做时间范围过滤（增量提取）

**实现：** `memory_store.py` 中的 `append_turn(session_id, turn_index, user_msg, assistant_msg, tool_calls, skills, has_error)` 函数

---

### 2. 三条长记忆抽取 Pipeline

每条 pipeline 读取 `groundtruth/history.jsonl` 中的对话记录，用 LLM 提取结构化知识，写入**中间层**。

#### Pipeline A：用户偏好（User Preferences）

**提取内容：**
- 用户常问的问题类型和关注维度
- 偏好的输出格式（表格 vs 文字、详细 vs 简洁）
- 常用的过滤条件和分析粒度
- 对回答风格的偏好（如"不要解释 SQL"、"给我百分比"）

**提取 prompt 核心逻辑：**
> 从以下对话中提取用户的偏好和习惯。只记录可复用的模式，忽略一次性的具体需求。

#### Pipeline B：AI 犯错经验（Lessons Learned）

**提取内容：**
- 用户纠正过的错误（字段名错、口径错、逻辑错）
- 导致超时或失败的查询模式
- 误解用户意图的案例和正确理解方式

**提取 prompt 核心逻辑：**
> 从以下标记为 has_error=true 的对话中，提取 AI 犯了什么错、正确做法是什么。格式为：错误描述 → 正确做法。

#### Pipeline C：业务规则（Business Rules）

**提取内容：**
- 对话中隐含或明确的业务逻辑（如"退款不算收入"）
- 用户澄清的数据口径（如"活跃客户指 30 天内有交易"）
- 表之间的关联关系和使用约束

**提取 prompt 核心逻辑：**
> 从以下对话中提取出的业务规则和数据约束。只保留通用性规则，不保留一次性的分析结论。

#### Pipeline 触发方式（三种）

Pipeline 的实际执行逻辑在 `extract_memory.py` 中，三种触发方式最终都调用同一个入口函数。

**方式一：用户触发（通过 skill）**

新增 skill `skills/extract-memory/SKILL.md`，用户在对话中说"提取记忆"、"总结一下"、"更新记忆"等触发词时，agent 激活该 skill，skill 指导 agent 调用 `extract_memory` 工具完成提取。

这样实现的好处：用户触发时 agent 可以汇报提取了什么、忘掉了什么，形成交互反馈。

**方式二：Session 结束自动触发（hook）**

在 `agent.py` 的 REPL 退出路径（`/quit`、`/exit`、EOF、KeyboardInterrupt）中调用提取函数：

```python
def on_session_end(agent: Agent) -> None:
    """Session 结束后自动运行记忆提取 pipeline。"""
    from extract_memory import run_extraction
    run_extraction()
```

这是静默执行，不需要 agent 参与，直接从 groundtruth 增量提取。

**方式三：AI 自觉标注（轻量 @tool，延迟提取）**

记忆抽取是重操作（涉及 LLM 调用做去重/冲突消解），不适合在对话中实时执行。因此 AI 只负责**轻量标注**，标记当前 turn 包含高价值信息，实际提取仍在 session 结束时批量完成。

注册一个极轻量的标注工具：

```python
@tool
def mark_for_memory(categories: list[str]) -> str:
    """标记当前对话轮次包含值得提取为长期记忆的内容。
    
    categories 可选值：user_preference, lesson_learned, business_rule
    当检测到用户纠正错误、表达偏好、或澄清业务规则时调用。
    """
    # 仅在当前 turn 的 groundtruth 记录上追加标注字段，无 LLM 调用
    mark_current_turn(categories)
    return f"已标记当前对话为记忆候选（{', '.join(categories)}）"
```

**工作原理：**
- `mark_for_memory` 只是在 `groundtruth/history.jsonl` 当前 turn 记录上写入 `"memory_hints": ["lesson_learned"]`，耗时 <1ms
- Session 结束时，提取 pipeline 优先处理有 `memory_hints` 标注的 turns，而非盲目扫描全部增量
- 即使 AI 标注频繁也没有性能问题，因为只是写一个字段

**System prompt 引导：**

> 当你观察到以下情况时，调用 mark_for_memory 标记：
> 1. 用户纠正了你的错误 → `["lesson_learned"]`
> 2. 用户表达了偏好 → `["user_preference"]`
> 3. 对话中出现新的业务规则 → `["business_rule"]`
> 这不会触发重计算，只是打个标记。

**容错：** 即使 AI 漏标或多标都不影响正确性——session 结束时 pipeline 仍会扫描所有未处理的 turns，hints 只是优先级加权，不是唯一来源。

**三种方式的关系：**

| 触发方式 | 时机 | 开销 | 作用 |
|----------|------|------|------|
| 用户触发（skill） | 用户主动要求时 | 重（LLM 提取） | 立即执行全量增量提取，有交互反馈 |
| Session 结束（hook） | 退出 REPL 时 | 重（LLM 提取） | 静默批量提取，优先处理有 hints 的 turns |
| AI 自觉（标注 tool） | 对话中实时 | 极轻（写字段） | 标记高价值 turn，为后续提取提供优先级 |

---

### 3. 记忆中间层（Memory Index）

**文件：** `memory/index.jsonl`

**职责：** 承载所有记忆管理逻辑（去重、冲突消解、遗忘），是 pipeline 输出和最终 markdown 之间的结构化存储。

**记录格式（每行一个 JSON 对象）：**

```json
{
  "memory_id": "mem_001",
  "category": "user_preference | lesson_learned | business_rule",
  "content": "用户偏好表格格式输出，不需要解释 SQL 语句",
  "created_at": "2026-08-28T10:35:00",
  "last_confirmed_at": "2026-08-28T10:35:00",
  "source_turns": ["session_20260828T103000_turn_003"],
  "status": "active | stale | superseded",
  "superseded_by": null
}
```

**字段说明：**

| 字段 | 类型 | 用途 |
|------|------|------|
| `memory_id` | string | 自增唯一 ID |
| `category` | enum | 三类之一，决定写入哪个 markdown |
| `content` | string | 记忆的自然语言表述 |
| `created_at` | string | 首次提取时间 |
| `last_confirmed_at` | string | 最近一次被新对话佐证的时间（用于时间衰减） |
| `source_turns` | list | 来源 turn_id 列表（可追溯） |
| `status` | enum | `active` 有效 / `stale` 过期待清理 / `superseded` 被新条目替代 |
| `superseded_by` | string\|null | 如果被替代，指向新 memory_id |

**去重逻辑（Pipeline 写入时）：**
1. LLM 提取出候选记忆条目
2. 遍历 `index.jsonl` 中 `status=active` 且同 `category` 的条目
3. 用 LLM 判断候选与已有条目的关系：
   - **重复** → 不新增，仅更新已有条目的 `last_confirmed_at` 和追加 `source_turns`
   - **冲突**（新认知覆盖旧认知）→ 旧条目 `status` 改为 `superseded`，`superseded_by` 指向新条目；新增新条目
   - **全新** → 直接新增

**遗忘机制（详细设计）：**

遗忘的本质是将 `index.jsonl` 中条目的 `status` 从 `active` 变为 `stale` 或 `superseded`，然后重新渲染 markdown（只保留 active 条目）。遗忘通过以下四种策略实现，执行时机统一在**每次提取 pipeline 运行时**附带执行（不单独调度）：

#### 策略一：冲突替代（Contradiction Supersede）

**触发时机：** 提取 pipeline 写入新记忆时

**逻辑：**
- 当 LLM 判断新条目与已有条目语义冲突（后来的认知否定早期认知）
- 旧条目 `status → superseded`，`superseded_by → 新 memory_id`
- 新条目正常写入

**示例：**
- 旧：`"退款交易应包含在总交易额中"`
- 新：`"退款交易不计入总交易额"`  → 旧条目被 supersede

#### 策略二：时间衰减（Staleness Decay）

**触发时机：** 每次提取 pipeline 运行时，扫描所有 active 条目

**逻辑：**
- 如果 `last_confirmed_at` 距今超过 N 天（默认 30 天），且该条目在最近 N 天的 groundtruth turns 中未被任何新对话佐证 → `status → stale`
- stale 条目不再出现在 markdown 中，但保留在 index 中
- 如果后续对话重新佐证了 stale 条目（pipeline 去重时命中）→ `status` 恢复为 `active`，`last_confirmed_at` 更新

**"佐证"的判断：** pipeline 提取出的候选条目与 stale 条目语义重复时，视为佐证。

#### 策略三：容量淘汰（Capacity Eviction）

**触发时机：** 每次提取 pipeline 写入新记忆后

**逻辑：**
- 每个 category 设置容量上限（默认 50 条 active）
- 超出时，按优先级淘汰：
  1. 先淘汰 `stale` 条目（已过期的优先删除）→ `status → superseded`
  2. 如果仍超限，淘汰 `last_confirmed_at` 最早的 `active` 条目 → `status → stale`

#### 策略四：合并压缩（Merge & Compress）

**触发时机：** 当同 category 的 active 条目超过阈值的 80%（默认 40 条）时

**逻辑：**
- 用 LLM 扫描同 category 所有 active 条目，识别语义相近的条目组
- 将每组合并为一条更精炼的表述，写入新条目
- 被合并的旧条目 `status → superseded`，`superseded_by → 新 memory_id`
- 新条目的 `source_turns` 合并所有旧条目的 source_turns

**示例：**
- 旧1：`"用户喜欢看百分比格式"`
- 旧2：`"用户要求比率转为百分比展示"`
- 合并为：`"用户偏好将比率类指标以百分比格式展示"`

#### 用户手动遗忘

除了上述自动策略，用户可通过两种方式手动触发遗忘：

1. **REPL 命令 `/forget <关键词>`** — 在 `index.jsonl` 中搜索 `content` 包含关键词的 active 条目，将其 `status → superseded`，然后重新渲染 markdown
2. **对话中告知 AI** — 如用户说"这条规则不对，忘掉它"，AI 调用 `forget_memory` 工具（轻量，只改 status 字段 + 重渲染 markdown）

```python
@tool
def forget_memory(keyword: str) -> str:
    """根据关键词遗忘匹配的长期记忆条目。"""
    from memory_store import forget_by_keyword
    count = forget_by_keyword(keyword)
    return f"已遗忘 {count} 条包含「{keyword}」的记忆"
```

#### 遗忘执行的整体流程

```
提取 pipeline 运行
    │
    ├─→ 写入新记忆时检查冲突 → 策略一（冲突替代）
    │
    ├─→ 写入完毕后扫描全量 active → 策略二（时间衰减）
    │
    ├─→ 检查容量 → 策略三（容量淘汰）
    │
    ├─→ 检查密度 → 策略四（合并压缩）
    │
    └─→ 重新渲染 markdown（只保留 active 条目）
```

---

### 4. Markdown 输出层（Context Injection）

**目录：** `memory/`

**文件：**
- `memory/user_preferences.md`
- `memory/lessons_learned.md`
- `memory/business_rules.md`

**生成方式：** 从 `index.jsonl` 中筛选 `status=active` 的条目，按 category 分组，渲染为结构化的 markdown。这是一个**纯投影操作**，无任何管理逻辑。

**刷新时机：** 每次 `/extract` 执行完毕后，以及每次遗忘操作后，自动重新渲染 markdown 文件。

---

#### `lessons_learned.md` 结构设计

每条经验教训需要包含犯错上下文，使 AI 能在相似场景下识别并避免重蹈覆辙。

```markdown
# 经验教训

## 1. 高风险用户数的计算条件是 OR 而非 AND

- **错误做法：** 使用 `risk_tolerance = 'High' AND fraud_flag = 'fraud'` 联合条件筛选
- **正确做法：** 使用 `risk_tolerance = 'High' OR fraud_flag = 'fraud'`，满足任一条件即计入
- **触发场景：** 用户询问"高风险用户数"或"欺诈用户"相关指标时
- **根因：** 误将"高风险偏好"和"有欺诈记录"理解为必须同时满足的条件

## 2. conversion_status 字段是字符串而非布尔值

- **错误做法：** `WHERE conversion_status = TRUE`
- **正确做法：** `WHERE conversion_status = 'True'`（字符串比较）
- **触发场景：** 查询产品转化率时
- **根因：** CSV 导入后布尔值被存储为字符串类型
```

**渲染规则：** 每条 lesson 渲染为一个二级标题 + 四个字段列表项：
- **错误做法** — AI 当时做了什么（具体的 SQL、逻辑或表述）
- **正确做法** — 应该怎么做
- **触发场景** — 什么样的用户问题/上下文会触发这个错误
- **根因** — 为什么会犯这个错（帮助 AI 理解而非死记）

---

#### `user_preferences.md` 结构设计

```markdown
# 用户偏好

## 输出格式
- 比率类指标以百分比格式展示，同时给出分子分母绝对值
- 优先使用表格呈现多维对比数据
- 不需要在回答中解释 SQL 语句本身

## 分析习惯
- 用户经常关注欺诈和高风险维度
- 时间粒度偏好按月聚合，除非明确要求按日
- 对比分析时需要同时给出绝对值和环比/同比变化

## 交互风格
- 回答简洁直接，先给结论再展开细节
- 不确定时直接说明，不要给模糊的推测
```

**渲染规则：** 按主题分组（输出格式、分析习惯、交互风格），每组为一个二级标题，条目为列表项。相近的偏好归入同一组，便于 AI 快速定位相关指引。

---

#### `business_rules.md` 结构设计

```markdown
# 业务规则

## 指标口径
- 总交易额不包含 Refund 类型交易，需要排除 `transaction_type = 'Refund'`
- "活跃客户"定义为近 30 天内有至少一笔交易的客户
- 高风险用户 = risk_tolerance='High' 的用户 OR 有过欺诈交易记录的用户（OR 关系）

## 数据约束
- fraud_flag 取值仅为 'fraud' 和 'no_fraud'，无空值
- conversion_status 为字符串 'True'/'False'，非布尔类型
- payment_history 的 amount 均为正数，不区分借贷方向

## 表关联规则
- customer_table 与 transaction_history 通过 customer_id 关联
- liability_table 与 payment_history 通过 liability_id 关联
- product_usage 与 product_table 通过 product_id 关联
```

**渲染规则：** 按领域分组（指标口径、数据约束、表关联规则），每组为二级标题。每条规则为一个列表项，表述为可直接执行的约束条件。

---

#### 中间层 → Markdown 的映射

`index.jsonl` 中的 `content` 字段存储的是**结构化内容**（非纯文本），以支持 markdown 渲染：

```json
{
  "memory_id": "mem_012",
  "category": "lesson_learned",
  "content": {
    "title": "高风险用户数的计算条件是 OR 而非 AND",
    "wrong": "使用 risk_tolerance = 'High' AND fraud_flag = 'fraud' 联合条件筛选",
    "correct": "使用 risk_tolerance = 'High' OR fraud_flag = 'fraud'，满足任一条件即计入",
    "trigger": "用户询问"高风险用户数"或"欺诈用户"相关指标时",
    "root_cause": "误将"高风险偏好"和"有欺诈记录"理解为必须同时满足的条件"
  },
  "status": "active",
  ...
}
```

```json
{
  "memory_id": "mem_005",
  "category": "user_preference",
  "content": {
    "group": "输出格式",
    "rule": "比率类指标以百分比格式展示，同时给出分子分母绝对值"
  },
  "status": "active",
  ...
}
```

```json
{
  "memory_id": "mem_020",
  "category": "business_rule",
  "content": {
    "group": "指标口径",
    "rule": "高风险用户 = risk_tolerance='High' 的用户 OR 有过欺诈交易记录的用户（OR 关系）"
  },
  "status": "active",
  ...
}
```

每个 category 的 `content` 字段结构不同，渲染器按 category 分别处理。

---

### 5. Session 启动加载

**加载时机：** `main()` 函数中，在创建 Agent 之前读取 `memory/` 目录下的 markdown 文件。

**加载方式：** 将记忆内容拼接到 system prompt 中：

```python
def load_memory() -> str:
    memory_dir = ROOT_DIR / "memory"
    if not memory_dir.exists():
        return ""
    
    sections = []
    for md_file in sorted(memory_dir.glob("*.md")):
        content = md_file.read_text(encoding="utf-8").strip()
        if content:
            sections.append(content)
    
    if not sections:
        return ""
    return "\n\n---\n\n".join(sections)
```

System prompt 结构变为：
```
[BASE_SYSTEM_PROMPT]

[长期记忆 - 用户偏好]
...

[长期记忆 - 经验教训]
...

[长期记忆 - 业务规则]
...
```

Markdown 文件是"干净"的，不含 ID、时间戳、status 等元数据，直接作为 prompt 的一部分注入。

---

## 文件结构

```
/workshop/demomcp/
├── agent.py              ← 修改：加载 memory，注册新 REPL 命令，自动追加 groundtruth
├── memory_store.py       ← 新建：groundtruth 追加 + memory 加载 + 遗忘操作
├── extract_memory.py     ← 新建：三条 pipeline + 去重/冲突消解 + markdown 渲染
├── groundtruth/
│   └── history.jsonl     ← append-only 对话记录
├── memory/
│   ├── index.jsonl       ← 中间层：结构化记忆索引（去重/状态管理）
│   ├── user_preferences.md   ← 投影：直接注入 prompt
│   ├── lessons_learned.md    ← 投影：直接注入 prompt
│   └── business_rules.md     ← 投影：直接注入 prompt
└── skills/
    └── ...（现有 skills 不变）
```
```

## 关键修改文件

1. **`agent.py`** — 加载 memory 到 system prompt；添加 `/save`、`/extract`、`/forget` REPL 命令；注册 `save_groundtruth` 工具
2. **`memory_store.py`**（新建）— `save_groundtruth()`、`load_memory()`、`forget_memory()` 函数
3. **`extract_memory.py`**（新建）— 三条 pipeline 的实现，调用 LLM 做提取和去重

## 验证方式

1. 启动 agent，进行一轮对话，输入 `/save` → 确认 `groundtruth/` 下生成 JSON 文件
2. 运行 `/extract` → 确认 `memory/` 下生成或更新 markdown 文件
3. 重启 agent → 确认 system prompt 中包含记忆内容
4. 输入 `/forget 某关键词` → 确认对应条目被删除
5. 保存重复内容后运行 extract → 确认不会产生重复条目
