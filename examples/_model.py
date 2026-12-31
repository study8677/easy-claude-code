"""L2/L8 共用的 OpenAI 兼容配置和工具协议。Offline by default without a key."""

import argparse
import json
import os

# max_turns 限制轮数，还要限制每轮调用数和单个调用的大小。
MAX_TOOL_CALLS = 16
MAX_ARGUMENTS = 8192


def cli_options():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mock", action="store_true", help="离线模拟，不调用 API")
    parser.add_argument("--non-interactive", action="store_true", help="运行一次示例")
    args = parser.parse_args()
    if not args.mock:
        try:
            from dotenv import load_dotenv
        except ImportError:
            pass
        else:
            load_dotenv()
    return args


def api_key():
    return os.getenv("OPENAI_API_KEY", "").strip() or os.getenv("DEEPSEEK_API_KEY", "").strip()


def model_name():
    model = os.getenv("OPENAI_MODEL", "").strip()
    if os.getenv("OPENAI_API_KEY", "").strip():
        return model or "gpt-4o-mini"
    return model or os.getenv("DEEPSEEK_MODEL", "").strip() or "deepseek-chat"


def get_client(*, asynchronous=False):
    """仅在真实调用时加载 SDK。Keep provider keys on their own endpoints."""
    try:
        import openai
    except ImportError as exc:
        raise RuntimeError("Live mode requires 'pip install openai' or use --mock") from exc
    key = api_key()
    if not key:
        raise RuntimeError("Set OPENAI_API_KEY or DEEPSEEK_API_KEY, or use --mock")
    base = os.getenv("OPENAI_BASE_URL", "").strip()
    if not base:
        # 传入 None 时 SDK 会再次读取环境变量，包括空字符串。
        base = "https://api.openai.com/v1" if os.getenv("OPENAI_API_KEY", "").strip() else "https://api.deepseek.com/v1"
    client = openai.AsyncOpenAI if asynchronous else openai.OpenAI
    return client(api_key=key, base_url=base)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "仅支持 python --version 和 echo TEXT",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    }
]


def validate_finish(reason: str, has_calls: bool) -> None:
    if reason != ("tool_calls" if has_calls else "stop"):
        raise ValueError(f"未完成或回复类型不符: {reason}")


def validate_calls(calls: list[dict]) -> None:
    """先验证整组调用，确保每个结果都能配对。JSON 内容错误由工具回复。"""
    if len(calls) > MAX_TOOL_CALLS:
        raise ValueError("单轮工具调用过多")
    ids = set()
    for call in calls:
        if not isinstance(call, dict) or call.get("type", "function") != "function":
            raise ValueError("无效的工具调用类型")
        cid, function = call.get("id"), call.get("function")
        if not isinstance(cid, str) or not cid.strip() or cid in ids or not isinstance(function, dict):
            raise ValueError("无效或重复的工具调用")
        ids.add(cid)
        name, raw = function.get("name"), function.get("arguments")
        if not isinstance(name, str) or not name.strip() or not isinstance(raw, str) or len(raw) > MAX_ARGUMENTS:
            raise ValueError("无效的工具名称或参数")


def parse_command(function: dict) -> str:
    """工具参数来自模型，必须验证。Treat model output as untrusted data."""
    if function.get("name") != "bash":
        raise ValueError("未知工具")
    raw = function.get("arguments")
    if not isinstance(raw, str) or len(raw) > MAX_ARGUMENTS:
        raise ValueError("无效的工具参数")
    try:
        args = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError("无效的 JSON") from exc
    if not isinstance(args, dict) or not isinstance(args.get("command"), str):
        raise ValueError("缺少字符串 command")
    return args["command"]
