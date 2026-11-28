"""评估报告统一落盘（卡① metrics.json 单一源的前置）。

每份评估报告在写出时统一补齐三件事，保证"旧口径结果归档绑 commit+模型+日期"
（求职升级方案 P0-1 卡①）：

- commit：落盘时刻的 git 短哈希（不在 git 环境时记 unknown，不阻塞离线评估）
- date：落盘日期
- model：调用方声明的执行模型口径（如 "rule-engine+fastembed（零 LLM）"、"qwen-plus"）

用法：
    from report_utils import write_report
    write_report(ROOT / "data/eval/xxx_eval.json", payload, model="...", note="口径说明")
"""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def current_commit() -> str:
    """当前 git 短哈希；无 git 环境（如容器内只拷了源码）时返回 unknown。"""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT, capture_output=True, text=True, timeout=10,
        )
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def write_report(path: Path, payload: dict, model: str, note: str | None = None) -> Path:
    """把 payload 补上元数据后写为 JSON。payload 自带的 note 优先（口径细节由脚本自述）。"""
    if note:
        payload.setdefault("note", note)
    payload["model"] = model
    payload["commit"] = current_commit()
    payload["date"] = date.today().isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
