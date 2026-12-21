#!/usr/bin/env python3
"""变异复核：向参考解注入 5 类典型“迁移做错/做漏”的缺陷，确认 verifier 能抓到（不通过）。

    python verifier/run_mutants.py                 # 全部 5 个变异（每个约 2–3 分钟）
    python verifier/run_mutants.py --only rounding

结果写入 evidence/mutants.txt 与 evidence/mutants-report.json。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
SOLUTION = REPO / "solution"
RUN = HERE / "run.py"
EVIDENCE = REPO / "evidence"

MUTANTS = [
    {
        "name": "rounding-floor",
        "desc": "把 half-up 取整改成向下取整（少 1 分钱）",
        "file": "app/pricing.py",
        "old": "    return (amount_cents * percent + 50) // 100",
        "new": "    return amount_cents * percent // 100",
    },
    {
        "name": "migration-snapshot-recompute",
        "desc": "迁移订单行时按图书当前价重算，丢掉旧价快照",
        "file": "app/migrate_legacy.py",
        "old": "                        unit_price_cents=it[\"unit_price_cents\"],",
        "new": "                        unit_price_cents=next(b[\"list_price_cents\"] for b in legacy[\"books\"] if b[\"id\"] == it[\"book_id\"]),",
    },
    {
        "name": "idempotency-hash-ignored",
        "desc": "同 key 不同请求体时不报 409，直接重放旧订单",
        "file": "app/orders.py",
        "old": """            if existing.request_hash != body_hash:
                raise ApiError(409, "idempotency_key_reused", "Idempotency-Key 已被用于不同的请求")
            order = db.get(Order, existing.order_id)""",
        "new": """            order = db.get(Order, existing.order_id)""",
    },
    {
        "name": "timezone-not-converted",
        "desc": "迁移时间不做 Asia/Shanghai → UTC 换算，直接把本地时间当 UTC",
        "file": "app/db.py",
        "old": "    return local.astimezone(timezone.utc).replace(tzinfo=None)",
        "new": "    return local.replace(tzinfo=None)",
    },
    {
        "name": "expiry-event-missing",
        "desc": "预留过期取消时不写事件（审计链缺失）",
        "file": "app/orders.py",
        "old": "    _event(db, order.id, \"cancelled\", \"pending_payment\", \"cancelled\", actor, now, {\"reason\": reason})",
        "new": "    pass  # 变异：漏写取消事件",
    },
]


def run_one(mutant: dict) -> dict:
    tmp = Path(tempfile.mkdtemp(prefix=f"mutant-{mutant['name']}-"))
    cand = tmp / "candidate"
    shutil.copytree(SOLUTION, cand, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
    target = cand / mutant["file"]
    text = target.read_text(encoding="utf-8")
    count = text.count(mutant["old"])
    if count != 1:
        raise RuntimeError(f"变异 {mutant['name']} 的替换锚点出现 {count} 次（应为 1）：{mutant['file']}")
    target.write_text(text.replace(mutant["old"], mutant["new"]), encoding="utf-8")
    report = tmp / "report.json"
    t0 = time.time()
    proc = subprocess.run(
        [sys.executable, str(RUN), "--candidate", str(cand), "--report", str(report)],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
    )
    elapsed = time.time() - t0
    data = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    shutil.rmtree(tmp, ignore_errors=True)
    return {
        "name": mutant["name"],
        "desc": mutant["desc"],
        "file": mutant["file"],
        "exit_code": proc.returncode,
        "resolved": data.get("resolved"),
        "score": data.get("score"),
        "failed_tests": data.get("failed_tests", []),
        "elapsed_s": round(elapsed, 1),
        "stdout_tail": "\n".join(proc.stdout.strip().splitlines()[-8:]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="变异复核")
    parser.add_argument("--only", default=None, help="只跑某个变异名")
    parser.add_argument("--out", default=str(EVIDENCE / "mutants.txt"))
    parser.add_argument("--json-out", default=str(EVIDENCE / "mutants-report.json"))
    args = parser.parse_args(argv)

    selected = [m for m in MUTANTS if not args.only or m["name"] == args.only]
    results = []
    lines = []
    for mutant in selected:
        print(f"▶ 运行变异 {mutant['name']}：{mutant['desc']} ...", flush=True)
        result = run_one(mutant)
        results.append(result)
        caught = result["resolved"] is False and result["exit_code"] != 0
        status = "CAUGHT" if caught else "MISSED"
        lines.append(
            f"[{status}] {result['name']}（{result['desc']}）\n"
            f"    score={result['score']} resolved={result['resolved']} exit={result['exit_code']} "
            f"failed={len(result['failed_tests'])} elapsed={result['elapsed_s']}s\n"
            f"    失败用例：{', '.join(t.split('::')[-1] for t in result['failed_tests'][:8])}"
            + (" ..." if len(result["failed_tests"]) > 8 else "")
        )
        print(lines[-1], flush=True)

    caught_n = sum(1 for r in results if r["resolved"] is False and r["exit_code"] != 0)
    header = f"变异复核：{caught_n}/{len(results)} 个变异被 verifier 捕获（期望全部 CAUGHT）\n"
    body = header + "\n".join(lines) + "\n"
    Path(args.out).write_text(body, encoding="utf-8")
    Path(args.json_out).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{header}写入：{args.out}")
    return 0 if caught_n == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
