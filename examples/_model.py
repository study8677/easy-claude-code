"""L2/L8 共用的 OpenAI 兼容配置和工具协议。Offline by default without a key."""

import argparse
import json
import os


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
    if not api_key():
        raise RuntimeError("Set OPENAI_API_KEY or DEEPSEEK_API_KEY, or use --mock")
    base = os.getenv("OPENAI_BASE_URL", "").strip()
    if not base and not os.getenv("OPENAI_API_KEY", "").strip():
        base = "https://api.deepseek.com/v1"
    client = openai.AsyncOpenAI if asynchronous else openai.OpenAI
    return client(api_key=api_key(), base_url=base or None)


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


def parse_command(function: dict) -> str:
    """工具参数来自模型，必须验证。Treat model output as untrusted data."""
    if function.get("name") != "bash":
        raise ValueError("未知工具")
    raw = function.get("arguments")
    if not isinstance(raw, str) or len(raw) > 8192:
        raise ValueError("无效的工具参数")
    try:
        args = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise ValueError("无效的 JSON") from exc
    if not isinstance(args, dict) or not isinstance(args.get("command"), str):
        raise ValueError("缺少字符串 command")
    return args["command"]
