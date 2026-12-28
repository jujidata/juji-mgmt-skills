"""Execute a documented Juji Open API tool using the local API Key."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from string import Formatter
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

SKILL_DIR = Path(__file__).resolve().parents[1]


def load_tools() -> dict:
    tools = {}
    for path in sorted((SKILL_DIR / "tools").glob("*.json")):
        toolset = json.loads(path.read_text(encoding="utf-8"))
        for tool in toolset["tools"]:
            tools[tool["name"]] = tool
    return tools


def load_config() -> dict:
    path = SKILL_DIR / "api-config.json"
    if not path.is_file():
        raise ValueError(
            "请复制 api-config.example.json 为 api-config.json 并填写实际 API Key。"
        )

    config = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("api-config.json 必须是 JSON 对象。")

    api_key = config.get("api_key")
    if (
        not isinstance(api_key, str)
        or not api_key.strip()
        or api_key.startswith(("YOUR_", "juji_sk_REPLACE_WITH_"))
    ):
        raise ValueError("请在 api-config.json 中填写实际 API Key。")

    return config


def build_url(tool: dict, params: dict, base_url: str) -> str:
    if not isinstance(params, dict):
        raise ValueError("--params 必须是 JSON 对象。")

    schema = tool["input_schema"]
    missing = set(schema.get("required", [])) - params.keys()
    if missing:
        raise ValueError("缺少必填参数：" + ", ".join(sorted(missing)))

    unknown = params.keys() - schema["properties"].keys()
    if unknown:
        raise ValueError("未知参数：" + ", ".join(sorted(unknown)))

    api = tool["api"]
    path_params = {}
    for _, name, _, _ in Formatter().parse(api["url"]):
        if name is None:
            continue
        value = params[name]
        if type(value) is not int or value < 1:
            raise ValueError(f"{name} 必须为正整数。")
        path_params[name] = value

    path = api["url"].format(**path_params)
    body_parameters = set(api.get("body_parameters", []))
    query = {
        name: value
        for name, value in params.items()
        if name not in path_params and name not in body_parameters
    }
    url = base_url.rstrip("/") + path
    if query:
        url += "?" + urlencode(query)
    return url


def run_tool(tool: dict, params: dict) -> dict:
    config = load_config()
    base_url = config.get("base_url") or "https://jujidata.com"
    if not isinstance(base_url, str):
        raise ValueError("base_url 必须是字符串。")

    url = build_url(tool, params, base_url)
    api = tool["api"]
    headers = {"X-API-Key": config["api_key"].strip(), "Accept": "application/json"}
    body = None
    if "body_parameters" in api:
        payload = {
            name: params[name] for name in api["body_parameters"] if name in params
        }
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(url, data=body, headers=headers, method=api["method"])
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def main() -> int:
    tools = load_tools()
    parser = argparse.ArgumentParser(description="调用据吉开放 API")
    parser.add_argument("tool", choices=sorted(tools), help="工具名称")
    params = parser.add_mutually_exclusive_group()
    params.add_argument("--params", help="工具参数 JSON 对象")
    params.add_argument("--params-file", type=Path, help="保存工具参数的 JSON 文件")
    parser.add_argument("--output", type=Path, help="将结果另存为 UTF-8 JSON")
    args = parser.parse_args()

    try:
        raw_params = (
            args.params_file.read_text(encoding="utf-8-sig")
            if args.params_file
            else args.params or "{}"
        )
        result = run_tool(tools[args.tool], json.loads(raw_params))
        response = json.dumps(result, ensure_ascii=False, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(response + "\n", encoding="utf-8")
            response = str(args.output.resolve())
    except HTTPError as exc:
        print(f"开放 API 请求失败（HTTP {exc.code}）。", file=sys.stderr)
        return 1
    except (ValueError, URLError, OSError) as exc:
        print(f"调用失败：{exc}", file=sys.stderr)
        return 1

    print(response)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
