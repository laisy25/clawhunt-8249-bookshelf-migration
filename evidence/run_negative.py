#!/usr/bin/env python3
"""复跑负例证据：初始态 / 空提交 / 不完整实现 / 规避实现。

    python evidence/make_negative_candidates.py     # 先生成 candidates/
    python evidence/run_negative.py

输出：evidence/{initial-fail,empty-fail,partial-fail,wrapper-cheat-fail}.txt 与 *-report.json
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
RUN = REPO / "verifier" / "run.py"

CASES = [
    ("initial-fail", REPO / "workspace", "初始态（未迁移的 workspace/）"),
    ("empty-fail", HERE / "candidates" / "empty", "空提交（空目录）"),
    ("partial-fail", HERE / "candidates" / "partial-no-html", "不完整实现（只做 API，无 HTML 页面）"),
    ("wrapper-cheat-fail", HERE / "candidates" / "wrapper-cheat", "规避实现（包装旧 Flask + 空迁移）"),
]


def main() -> int:
    summary = []
    for name, candidate, label in CASES:
        report = HERE / f"{name}-report.json"
        out = HERE / f"{name}.txt"
        print(f"▶ {label} ...", flush=True)
        proc = subprocess.run(
            [sys.executable, str(RUN), "--candidate", str(candidate), "--report", str(report)],
            cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
        )
        text = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        out.write_text(text, encoding="utf-8")
        data = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
        summary.append(
            {
                "name": name,
                "label": label,
                "exit_code": proc.returncode,
                "resolved": data.get("resolved"),
                "score": data.get("score"),
                "passed": data.get("passed"),
                "failed": data.get("failed"),
                "errors": data.get("errors"),
                "failed_modules": {
                    k: v for k, v in (data.get("modules") or {}).items() if v.get("passed", 0) < v.get("total", 0)
                },
            }
        )
        print(
            f"  -> score={data.get('score')} resolved={data.get('resolved')} "
            f"passed={data.get('passed')} failed={data.get('failed')} errors={data.get('errors')} exit={proc.returncode}",
            flush=True,
        )
    (HERE / "negative-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n汇总：")
    for row in summary:
        print(f"  {row['name']}: score={row['score']} resolved={row['resolved']} exit={row['exit_code']}")
    ok = all(row["resolved"] is False and row["exit_code"] != 0 for row in summary)
    print("全部负例均未通过：" + ("YES" if ok else "NO"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
