"""探测当前 API key 上哪些模型可用（免费额度检测）。

用途：某个模型的免费额度用完后（调用报 Arrearage/配额错误），跑本脚本
看看 key 上还有哪些模型能用，然后把 .env 的 LLM_MODEL 换成可用模型。

原理：对候选模型各发一个 max_tokens=16 的最小调用——成功的即当前可用
（每个可用模型消耗约 20 token 免费额度，这是探测的必要成本）；欠费/配额类
错误即不可用；限流类错误（429/tpm-rpm）单独标注——key 有效但暂时被打墙，
稍后重试即可，不代表要换模型。models 列表接口只反映"key 能看到哪些模型"，
不代表有额度，所以必须实调探测。**默认候选动态发现**（当前网关 /v1/models
现取，按"生产模型 → fallback → 其余文本模型"排序）——2026-11-28 网关批量
改名（deepseek-v4-flash→deepseek-flash、glm-5.2→glm-5.3）导致内置清单全灭，
此类失效以动态发现根治。

用法（仓库根目录）:
    python scripts/check_models.py                  # 动态发现并探测（推荐）
    python scripts/check_models.py --list flash     # 只列出名字含 flash 的模型
    python scripts/check_models.py --models deepseek-flash,glm-5.3
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openai import OpenAI  # noqa: E402
from src.utils.config import settings  # noqa: E402
from src.utils.logger import get_logger  # noqa: E402

logger = get_logger(__name__)

# 动态发现不可用时的兜底清单（按价格从低到高；网关改名后以 /v1/models 现取为准）
FALLBACK_CANDIDATES = [
    "deepseek-flash",
    "glm-5.3",
    "kimi-k3",
    "sensenova-6.8-flash",
    "sensenova-u1.5-lite",
    "qwen-flash",
    "qwen-turbo",
    "qwen-plus",
]

_SKIP_KEYWORDS = (
    "asr", "audio", "livetranslate", "mt", "omni", "coder", "tts", "vl-ocr",
    "embedding", "rerank", "image", "wan", "speech", "rumo", "deep-research",
)


def list_models(client: OpenAI, keyword: str | None = None) -> list[str]:
    models = sorted(m.id for m in client.models.list())
    if keyword:
        models = [m for m in models if keyword.lower() in m.lower()]
    return models


def text_models(client: OpenAI) -> list[str]:
    return [
        m for m in list_models(client)
        if not any(k in m.lower() for k in _SKIP_KEYWORDS)
    ]


def probe(client: OpenAI, model: str) -> tuple[str, str]:
    """最小调用探测。返回 (状态, 说明)：ok=可用 / throttled=限流 / fail=不可用。"""
    try:
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "回复两个字：可用"}],
            max_tokens=16,
            temperature=0,
        )
        text = (r.choices[0].message.content or "").strip()[:20]
        return "ok", text
    except Exception as e:
        detail = f"{type(e).__name__}: {str(e)[:70]}"
        blob = f"{type(e).__name__} {str(e)[:200]}".lower()
        if "rate" in blob or "429" in blob or "tpm" in blob or "rpm" in blob:
            return "throttled", detail
        return "fail", detail


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", default=None, help="逗号分隔的待探测模型（缺省动态发现）")
    parser.add_argument(
        "--list", dest="list_kw", default=None, help="只列出名字含该关键词的模型，不探测"
    )
    parser.add_argument("--all", action="store_true", help="探测 key 下全部文本生成模型（较慢）")
    args = parser.parse_args()

    client = OpenAI(api_key=settings.dashscope_api_key, base_url=settings.llm_base_url)

    if args.list_kw:
        for m in list_models(client, args.list_kw):
            print(m)
        return 0

    if args.all:
        candidates = text_models(client)
    elif args.models:
        candidates = [m.strip() for m in args.models.split(",")]
    else:
        # 动态发现：生产模型与 fallback 优先，其余文本模型殿后
        try:
            visible = text_models(client)
        except Exception as e:
            logger.warning("/v1/models 动态发现失败（%s），退回内置兜底清单", e)
            visible = []
        head = [settings.llm_model, *(settings.app_config("llm").get("fallback_models") or [])]
        candidates = list(dict.fromkeys(head + visible)) or list(FALLBACK_CANDIDATES)

    print(f"当前 LLM_MODEL={settings.llm_model}，探测 {len(candidates)} 个候选：")
    usable: list[str] = []
    throttled: list[str] = []
    for model in candidates:
        status, detail = probe(client, model)
        mark = {"ok": "OK  ", "throttled": "RATE", "fail": "FAIL"}[status]
        print(f"  {mark} {model:<28} {detail}")
        if status == "ok":
            usable.append(model)
        elif status == "throttled":
            throttled.append(model)

    print()
    if settings.llm_model in usable:
        print(f"当前模型 {settings.llm_model} 仍可用。")
    elif usable:
        print(f"当前模型 {settings.llm_model} 不可用，可切换到（按列表顺序）：")
        for m in usable:
            print(f"  sed -i 's/^LLM_MODEL=.*/LLM_MODEL={m}/' .env   # → {m}")
    elif throttled:
        print("无探测成功的模型，但以下模型 key 有效、只是被网关限流（稍后重试即可，不必换模型）：")
        for m in throttled:
            print(f"  - {m}")
        return 2
    else:
        print("所有候选均不可用：key 失效/额度耗尽/欠费，或网关地址不对——请到对应控制台确认。")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
