"""方向④评估门禁：把 evaluate.py 干跑挂进 pytest 测试套件。

规则引擎是确定性逻辑（无 LLM），基线 100% 召回。门禁 min_recall=0.98 / max_fpr=0.02
抓回归——任何规则改动让指标跌破即失败。

**2026-11-14 起门禁包含缺失型（absence）**：eval/gate 集已补 `expected_absence_rules`
标注（21 案 / 34 条期望，按 `DISC-XXX-NN` 前缀匹配而非 rule_id——id 会因重灌库变化）。

阈值轨迹（记下来，免得后人以为一开始就是 0.02）：
- 只有 regex/keyword 时 0.5%；
- 加入 absence 后升到 2.4%（3 条已知误报），一度放宽到 0.03；
- 加入 semantic 后真命中变多，回落到 1.4%，于是**收回 0.02**。
放宽只是为了"让新能力进得来"，能力补齐后必须收回去——否则阈值就变成了"慢慢变松"。

注意：PRD §9 的「召回率 ≥ 91%」是全 LLM 混合管线目标（评估门槛 _scan_full），
这里只门禁 rule 引擎（快、无 key 依赖），阈值刻意高于 PRD。

依赖真实 DB（skipif，同 test_rule_tuning）：evaluate.py 需从 rules 表加载生效规则。
**测试库的种子必须与生产一致**（见 scripts/dev/init_test_db.py 的 _SEEDERS）：
fcr_test 曾长期只有 51 条规则，评估跑出来是"规则缺失导致的低召回"，看起来却是绿的。
"""

import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from src.infrastructure.database.mysql import SessionLocal

MIN_RECALL = 0.98
MAX_FPR = 0.02
REPO_ROOT = Path(__file__).resolve().parents[2]


def _db_ready() -> bool:
    try:
        db = SessionLocal()
        db.execute(text("SELECT 1"))
        db.close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _db_ready(), reason="数据库不可用")
def test_rule_engine_eval_gate():
    """规则引擎干跑评估必须通过门禁（当前基线 100%/0%，阈值 0.98/0.02）。

    评估集优先用 gate_cases.json（真实人工复核回流产物，只增不减），
    不存在时回退合成基准 eval_cases.json——CI 必须守住增量后的回归基准。
    """
    gate_cases = REPO_ROOT / "scripts" / "evaluate" / "gate_cases.json"
    cases_file = (
        ["--cases", str(gate_cases)] if gate_cases.exists()
        else ["--cases", str(REPO_ROOT / "scripts" / "evaluate" / "eval_cases.json")]
    )
    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "evaluate" / "evaluate.py"),
            "--engine",
            "rule",
            *cases_file,
            "--min-recall",
            str(MIN_RECALL),
            "--max-fpr",
            str(MAX_FPR),
            # 2026-11-14：缺失型纳入门禁（标注已补齐，见模块 docstring）
            "--include-absence",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",  # evaluate.py 输出强制 UTF-8，Windows 默认 GBK 会解码失败
        errors="replace",
        timeout=300,
    )
    # 失败时把评估输出打出来便于定位回归点
    if result.returncode != 0:
        print(result.stdout[-4000:])
        print(result.stderr[-2000:])
    assert result.returncode == 0, (
        f"评估门禁未通过（min_recall={MIN_RECALL}, max_fpr={MAX_FPR}），见上方输出"
    )
