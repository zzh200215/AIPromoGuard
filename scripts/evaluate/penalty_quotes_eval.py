"""在真实罚单原文上跑引擎：监管认定的违规语句，我们认不认得出。

与合成集的根本区别
------------------
`eval_cases.json` 是我们**照着规则**写的样本，测的是"规则有没有写对"。
这里的句子是监管决定书里**逐字引用**的违法事实，测的是"规则能不能认出真实世界的话"。
两者不能互相替代：前者过拟合风险高，后者样本少但无偏。

口径（避免把结果读成"召回 100% 很好"）
------------------------------------
- 单句样本，没有上下文。真实材料里同一句话可能因为邻近披露而不该报，这里一律按"该报"算，
  对引擎偏严。
- **absence 单独统计**。单句营销语几乎必然"缺风险提示"，用它算召回是白送分。
  主指标（`recall_core`）不含 absence，含 absence 的另列一栏。
- 只对 `scope=in_scope` 的行算主指标；私募类单列，不进分母。

用法：
    python scripts/evaluate/penalty_quotes_eval.py [--write]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.core.rule_engine import rule_scanner  # noqa: E402
from src.infrastructure.database.mysql import SessionLocal  # noqa: E402
from src.models import Rule  # noqa: E402
from src.parsers.base import TextBlock  # noqa: E402


def _load_rules() -> list:
    db = SessionLocal()
    try:
        return db.query(Rule).filter(Rule.is_active == 1, Rule.status == "active").all()
    finally:
        db.close()


def main() -> None:
    write = "--write" in sys.argv
    payload = json.loads(
        (ROOT / "scripts/evaluate/penalty_quotes.json").read_text(encoding="utf-8")
    )
    quotes = payload["quotes"]
    rules = _load_rules()

    rows = []
    for q in quotes:
        block = [TextBlock(text=q["text"], page=1, paragraph=1, heading=False)]
        hits = rule_scanner.scan(block, rules, domain=q.get("domain"))
        absence = rule_scanner.scan_document(block, rules, domain=q.get("domain"))
        kinds = {(h.rule_type or "?") for h in hits}
        rows.append(
            {
                "id": q["id"],
                "scope": q.get("scope"),
                "domain": q.get("domain"),
                "text": q["text"][:60],
                "violation_type": q.get("violation_type"),
                "core_hits": [
                    {"rule": h.rule_name[:26], "type": h.rule_type, "conf": h.confidence}
                    for h in hits
                ],
                "absence_hits": [h.rule_name[:26] for h in absence],
                "core_detected": bool(hits),
                "semantic_detected": any(h.rule_type == "semantic" for h in hits),
                "kinds": sorted(kinds),
            }
        )

    # 主指标口径：in_scope（公募基金销售/银行理财/保险）+ adjacent（类金融/网贷广告）。
    # 为什么把 adjacent 并进来：in_scope 里能拿到**逐字原文**的罚单太少（8 条），
    # 而 adjacent 那批是《广告法》第二十五条下的同类违规、宣传语言高度同源。
    # 合并是为了样本量，不是为了好看——in_scope 单独也报一行，读者可以只看纯 scope 数字。
    main = [r for r in rows if r["scope"] in ("in_scope", "adjacent")]
    in_scope = [r for r in rows if r["scope"] == "in_scope"]
    adjacent = [r for r in rows if r["scope"] == "adjacent"]
    out_scope = [r for r in rows if r["scope"].startswith("out_of_scope")]

    def rate(subset, key="core_detected"):
        n = len(subset)
        k = sum(1 for r in subset if r[key])
        return k, n, (k / n if n else 0.0)

    k, n, r_core = rate(main)
    ki, ni, r_in = rate(in_scope)
    kj, nj, r_adj = rate(adjacent)
    ks, _, r_sem = rate(main, "semantic_detected")
    ka, _, r_abs = rate(main, "absence_hits")
    print(
        f"真实罚单原文 {len(rows)} 条"
        f"（主口径 {n} = in_scope {ni} + adjacent {nj} / out {len(out_scope)}）\n"
    )
    print("主口径逐条：")
    for r in sorted(main, key=lambda x: (x["scope"], x["id"])):
        mark = "✓" if r["core_detected"] else "✗"
        who = ",".join(h["rule"][:18] for h in r["core_hits"][:2]) or "—"
        print(f"  {mark} {r['id']:18s} [{r['scope'][:8]:8s}] {r['text'][:30]:32s} {who}")

    print("\nout_of_scope（私募，仅参照）：")
    for r in out_scope:
        mark = "✓" if r["core_detected"] else "✗"
        print(f"  {mark} {r['id']:16s} {r['text'][:40]}")

    print(f"\n主指标（不含 absence）：{k}/{n} = {r_core:.1%}")
    print(f"  ├ in_scope 单列：{ki}/{ni} = {r_in:.1%}")
    print(f"  └ adjacent 单列：{kj}/{nj} = {r_adj:.1%}")
    print(f"其中语义规则命中：{ks}/{n} = {r_sem:.1%}")
    print(f"缺失型命中（单句必然缺披露，白送分，仅参考）：{ka}/{n} = {r_abs:.1%}")
    print(f"out_of_scope 命中：{sum(1 for r in out_scope if r['core_detected'])}/{len(out_scope)}")

    if write:
        out = ROOT / "data/eval/penalty_quotes_eval.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(
                {
                    "note": "单句样本、无上下文；主指标不含 absence；主口径=in_scope+adjacent",
                    "main": {"hit": k, "n": n, "rate": round(r_core, 4)},
                    "in_scope": {"hit": ki, "n": ni, "rate": round(r_in, 4)},
                    "adjacent": {"hit": kj, "n": nj, "rate": round(r_adj, 4)},
                    "semantic_only": {"hit": ks, "rate": round(r_sem, 4)},
                    "rows": rows,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"已写入 {out}")


if __name__ == "__main__":
    main()
