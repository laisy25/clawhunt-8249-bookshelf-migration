#!/usr/bin/env python3
"""生成 evidence/SHA256SUMS.txt 与 evidence/env-freeze.txt（可单独运行，无需整跑 run_all）。

    python evidence/gen_manifest.py
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EVIDENCE = REPO / "evidence"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    targets = [
        "TASK.md", "README.md", "SOURCES.md", "RIGHTS.md", "LICENSE",
        "workspace/data/legacy.sqlite", "verifier/fixtures/seed-legacy.sqlite",
        "verifier/run.py", "verifier/run_mutants.py", "verifier/DESIGN.md", "verifier/TEST-CASES.md",
        "evidence/reference-report.json", "evidence/alt-report.json",
        "evidence/negative-summary.json", "evidence/mutants-report.json",
    ]
    targets += [str(p.relative_to(REPO)).replace("\\", "/") for p in sorted((REPO / "verifier" / "tests").glob("test_*.py"))]
    targets += [str(p.relative_to(REPO)).replace("\\", "/") for p in sorted((REPO / "solution" / "app").glob("*.py"))]
    lines = []
    for rel in targets:
        path = REPO / rel
        if path.is_file():
            lines.append(f"{sha256(path)}  {rel}")
    (EVIDENCE / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("hashes:", len(lines))

    freeze = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    header = f"# python {sys.version.split()[0]} / {sys.platform}\n# pip freeze 快照（本机验证环境；直接依赖已固定在 requirements.txt）\n"
    (EVIDENCE / "env-freeze.txt").write_text(header + freeze.stdout, encoding="utf-8")
    print("freeze lines:", len(freeze.stdout.splitlines()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
