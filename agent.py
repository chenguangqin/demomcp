from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from mcp import StdioServerParameters, stdio_client
from strands import Agent
from strands.models import BedrockModel
from strands.tools.decorator import tool
from strands.tools.mcp import MCPClient
from strands.vended_plugins.skills import AgentSkills

from memory_store import (
    append_turn,
    forget_by_keyword,
    generate_session_id,
    mark_turn_hints,
    render_markdown,
)

ROOT_DIR = Path(__file__).resolve().parent
MEMORY_DIR = ROOT_DIR / "memory"

BASE_SYSTEM_PROMPT = """
你是一个企业数据分析助手。所有涉及数据的事实、指标和结论都必须来自可用的 MCP
数据工具，不得编造表、字段或数值。回答时给出关键口径和支持结论的数值；现有数据
不足以支持结论时，明确说明证据边界。不要把相关性表述为已证实的因果关系。

当你观察到以下情况时，调用 mark_for_memory 标记：
1. 用户纠正了你的错误 → ["lesson_learned"]
2. 用户表达了偏好 → ["user_preference"]
3. 对话中出现新的业务规则 → ["business_rule"]
这不会触发重计算，只是打个标记。
""".strip()


def build_model() -> Any:
    provider = os.getenv("MODEL_PROVIDER", "bedrock").lower()
    model_id = os.getenv(
        "MODEL_ID",
        "us.anthropic.claude-sonnet-4-6"
        if provider == "bedrock"
        else "gpt-4o",
    )
    temperature = float(os.getenv("MODEL_TEMPERATURE", "0"))

    if provider == "bedrock":
        from botocore.config import Config as BotocoreConfig

        return BedrockModel(
            model_id=model_id,
            region_name=os.getenv("AWS_REGION", "us-west-2"),
            temperature=temperature,
            boto_client_config=BotocoreConfig(read_timeout=600),
        )

    if provider == "openai":
        from strands.models.openai import OpenAIModel

        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise RuntimeError(
                "MODEL_PROVIDER=openai requires OPENAI_API_KEY in the environment or .env"
            )
        client_args = {"api_key": api_key}
        if base_url := os.getenv("OPENAI_BASE_URL"):
            client_args["base_url"] = base_url
        return OpenAIModel(
            client_args=client_args,
            model_id=model_id,
            params={
                "max_tokens": int(os.getenv("MODEL_MAX_TOKENS", "4096")),
                "temperature": temperature,
            },
        )

    raise RuntimeError(
        f"Unsupported MODEL_PROVIDER '{provider}'. Use 'bedrock' or 'openai'."
    )


REPORTS_DIR = ROOT_DIR / "reports"

_session_id: str = ""
_turn_index: int = 0


def load_memory() -> str:
    if not MEMORY_DIR.exists():
        return ""
    sections = []
    for md_file in sorted(MEMORY_DIR.glob("*.md")):
        content = md_file.read_text(encoding="utf-8").strip()
        if content:
            sections.append(content)
    if not sections:
        return ""
    return "\n\n---\n\n".join(sections)


@tool
def write_report(filename: str, content: str) -> str:
    """将分析报告内容写入文件。filename 为文件名（如 report.html），content 为完整文件内容。"""
    REPORTS_DIR.mkdir(exist_ok=True)
    file_path = REPORTS_DIR / filename
    file_path.write_text(content, encoding="utf-8")
    return f"报告已保存至 {file_path}"


@tool
def mark_for_memory(categories: list[str]) -> str:
    """标记当前对话轮次包含值得提取为长期记忆的内容。
    categories 可选值：user_preference, lesson_learned, business_rule
    """
    global _session_id, _turn_index
    if _session_id and _turn_index > 0:
        mark_turn_hints(_session_id, _turn_index, categories)
    return f"已标记当前对话为记忆候选（{', '.join(categories)}）"


@tool
def forget_memory(keyword: str) -> str:
    """根据关键词遗忘匹配的长期记忆条目。"""
    count = forget_by_keyword(keyword)
    render_markdown()
    return f"已遗忘 {count} 条包含「{keyword}」的记忆"


@tool
def extract_memory() -> str:
    """运行记忆提取 pipeline，从对话历史中提取长期记忆。"""
    from extract_memory import run_extraction

    result = run_extraction()
    return (
        f"提取完成：处理了 {result['turns_processed']} 轮对话，"
        f"新增 {result['new_memories']} 条记忆。"
    )


@tool
def web_search(query: str, max_results: int = 5) -> str:
    """使用 DuckDuckGo 搜索网络。query 为搜索关键词，max_results 为返回结果数量（默认5）。"""
    from duckduckgo_search import DDGS

    with DDGS() as ddgs:
        results = list(ddgs.text(query, max_results=max_results))
    if not results:
        return "未找到相关结果。"
    lines = []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. [{r['title']}]({r['href']})")
        lines.append(f"   {r['body']}")
    return "\n".join(lines)


@tool
def get_current_datetime() -> str:
    """获取当前的日期和时间（本地时区）。"""
    from datetime import datetime

    now = datetime.now()
    return now.strftime("%Y-%m-%d %H:%M:%S (%A)")


def build_tools() -> list[Any]:
    """Connect to the local MCP server via stdio and return its tools."""
    mcp_client = MCPClient(
        lambda: stdio_client(
            StdioServerParameters(
                command="uv",
                args=["run", "mcp_server.py"],
                cwd=str(ROOT_DIR),
            )
        )
    )
    return [mcp_client, write_report, mark_for_memory, forget_memory, extract_memory, web_search, get_current_datetime]


def build_plugins(mode: str) -> list[Any]:
    """Load skills from the skills directory in skill mode."""
    if mode == "baseline":
        return []
    return [AgentSkills(skills=str(ROOT_DIR / "skills"))]


def reset_agent(agent: Agent) -> None:
    agent.messages.clear()
    for key in agent.state.get():
        agent.state.delete(key)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Strands MCP data agent teaching demo"
    )
    parser.add_argument(
        "--mode",
        choices=("baseline", "skill"),
        default="skill",
        help="baseline 不加载 skill；skill 模式需由学员完成 build_plugins()",
    )
    parser.add_argument(
        "-p",
        "--prompt",
        help="执行单轮问题；省略后进入连续对话模式",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="输出 Strands 调试日志",
    )
    return parser


def on_session_end() -> None:
    from extract_memory import run_extraction
    print("\n正在提取记忆...")
    result = run_extraction()
    print(f"处理了 {result['turns_processed']} 轮对话，新增 {result['new_memories']} 条记忆。")


def run_repl(agent: Agent) -> None:
    global _session_id, _turn_index
    print("进入连续对话。输入 /quit 退出，/reset 清空对话，/forget <关键词> 遗忘记忆，/extract 手动提取记忆。")
    while True:
        try:
            prompt = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            on_session_end()
            return

        if not prompt:
            continue
        if prompt in {"/quit", "/exit"}:
            on_session_end()
            return
        if prompt == "/reset":
            reset_agent(agent)
            print("对话已清空。")
            continue
        if prompt.startswith("/forget "):
            keyword = prompt[len("/forget "):].strip()
            if keyword:
                count = forget_by_keyword(keyword)
                render_markdown()
                print(f"已遗忘 {count} 条包含「{keyword}」的记忆。")
            continue
        if prompt == "/extract":
            on_session_end()
            continue

        _turn_index += 1
        result = agent(prompt)
        assistant_msg = ""
        if hasattr(result, "message") and result.message:
            content = result.message.get("content", [])
            text_parts = [b.get("text", "") for b in content if isinstance(b, dict) and "text" in b]
            assistant_msg = "\n".join(text_parts)
        append_turn(
            session_id=_session_id,
            turn_index=_turn_index,
            user_message=prompt,
            assistant_message=assistant_msg,
        )


def main(argv: list[str] | None = None) -> int:
    global _session_id, _turn_index
    load_dotenv(ROOT_DIR / ".env")
    args = build_parser().parse_args(argv)

    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(levelname)s | %(name)s | %(message)s",
        )

    _session_id = generate_session_id()
    _turn_index = 0

    memory_content = load_memory()
    system_prompt = BASE_SYSTEM_PROMPT
    if memory_content:
        system_prompt = f"{BASE_SYSTEM_PROMPT}\n\n---\n\n{memory_content}"

    agent = Agent(
        model=build_model(),
        system_prompt=system_prompt,
        tools=build_tools(),
        plugins=build_plugins(args.mode),
    )
    print(f"[mode={args.mode}, provider={os.getenv('MODEL_PROVIDER', 'bedrock')}]")
    if args.prompt:
        _turn_index += 1
        agent(args.prompt)
    else:
        run_repl(agent)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
