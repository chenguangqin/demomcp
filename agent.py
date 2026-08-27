from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from strands import Agent
from strands.models import BedrockModel

ROOT_DIR = Path(__file__).resolve().parent

BASE_SYSTEM_PROMPT = """
你是一个企业数据分析助手。所有涉及数据的事实、指标和结论都必须来自可用的 MCP
数据工具，不得编造表、字段或数值。回答时给出关键口径和支持结论的数值；现有数据
不足以支持结论时，明确说明证据边界。不要把相关性表述为已证实的因果关系。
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
        return BedrockModel(
            model_id=model_id,
            region_name=os.getenv("AWS_REGION", "us-west-2"),
            temperature=temperature,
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


def build_tools() -> list[Any]:
    """Student task: connect mcp_server.py and return its tools."""
    return []


def build_plugins(mode: str) -> list[Any]:
    """Student task: load the data-investigation skill in skill mode."""
    if mode == "baseline":
        return []
    return []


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
        default="baseline",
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


def run_repl(agent: Agent) -> None:
    print("进入连续对话。输入 /quit 退出，/reset 清空对话。")
    while True:
        try:
            prompt = input("\n你> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return

        if not prompt:
            continue
        if prompt in {"/quit", "/exit"}:
            return
        if prompt == "/reset":
            reset_agent(agent)
            print("对话已清空。")
            continue
        agent(prompt)


def main(argv: list[str] | None = None) -> int:
    load_dotenv(ROOT_DIR / ".env")
    args = build_parser().parse_args(argv)

    if args.debug:
        logging.basicConfig(
            level=logging.DEBUG,
            format="%(levelname)s | %(name)s | %(message)s",
        )

    agent = Agent(
        model=build_model(),
        system_prompt=BASE_SYSTEM_PROMPT,
        tools=build_tools(),
        plugins=build_plugins(args.mode),
    )
    print(f"[mode={args.mode}, provider={os.getenv('MODEL_PROVIDER', 'bedrock')}]")
    if args.prompt:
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
