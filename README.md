# Strands + MCP 查数 Agent 教学项目

这是一个学员 starter project，包含：

- 可直接调用 Amazon Bedrock 的 Strands Agent。
- 已实现的 DuckDB MCP Server 和 7 张虚构金融业务数据表。
- 尚未完成的 MCP Client 接入。
- 尚未完成的查数与根因分析 Skill。

学员先把 Strands Agent 接到 MCP Server，再只通过 Skill 约束分析方法，对比
`baseline` 与 `skill` 的表现。

## 项目结构

```text
.
├── agent.py                              # Agent 入口与学员 TODO
├── mcp_server.py                         # 已实现的 DuckDB MCP Server
├── dataset_utils.py                      # datasets.zip 按需解压
├── datasets.zip                          # 虚构业务数据
├── skills/
│   └── data-investigation/
│       └── SKILL.md                      # 学员需要完成
├── docs/
│   ├── lab.md                            # 实验任务与评价标准
│   └── comparison-record.md              # 对照实验记录表
└── tests/
```

## 环境准备

要求 Python 3.12+，推荐使用 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync
```

默认使用：

```dotenv
MODEL_PROVIDER=bedrock
MODEL_ID=us.anthropic.claude-sonnet-4-6
AWS_REGION=us-west-2
```

Strands 支持 AWS CLI credentials、环境变量、IAM Role 和 Bedrock API Key。

## 验证模型

starter 尚未连接 MCP，但可以直接验证 Strands 与 Bedrock：

```bash
uv run python agent.py --mode baseline -p "请只回复：MODEL_OK"
```

也可以进入连续对话：

```bash
uv run python agent.py --mode baseline
```

对话中使用 `/reset` 清空消息和插件状态，使用 `/quit` 退出。

## 学员任务

### 任务一：接入 MCP

只修改 `agent.py` 中的 `build_tools()`，连接本地 `mcp_server.py`，并把 MCP 工具提供给
Strands Agent。MCP Server 使用 stdio transport；连接应在整个 Agent 对话期间保持有效，
退出时正确关闭。

完成后，baseline 模式应能回答真实数据问题，而不是自行编造数字。

### 任务二：编写 Skill

1. 完成 `skills/data-investigation/SKILL.md` 正文。
2. 完成 `agent.py` 中的 `build_plugins()`。
3. 保证 baseline 不加载 Skill，skill 模式只增加该 Skill，不改变模型和 MCP 工具。

Skill 应约束通用工作方法，不应写死测试题对应的 SQL、数字或结论。详细要求见
[docs/lab.md](docs/lab.md)。

## MCP Server

Server 已提供以下工具：

| 工具 | 用途 |
| --- | --- |
| `list_tables` | 发现可用表 |
| `describe_table` | 查看字段、类型和样例 |
| `get_table_stats` | 查看表规模 |
| `query_data` | 执行单条只读 DuckDB SQL |

首次启动 Server 时会从 `datasets.zip` 解压 7 个 CSV。`query_data` 只接受 `SELECT`
或只读 CTE，拒绝写操作和外部文件读取，每次最多返回 500 行。

## 测试

```bash
uv run pytest
```

自动化测试只验证 starter、数据和 MCP Server，不包含学员任务答案。模型输出质量使用
实验量表人工评价。

## 参考

- [Strands Python Quickstart](https://strandsagents.com/docs/user-guide/quickstart/python/)
- [Strands MCP Tools](https://strandsagents.com/docs/user-guide/concepts/tools/mcp-tools/)
- [Strands Agent Skills](https://strandsagents.com/docs/user-guide/concepts/plugins/skills/)
