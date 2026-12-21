"""CLI：生成 legacy 合成数据库。用法：python scripts/seed_legacy.py --out data/legacy.sqlite"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from legacy_app.seed import build_database  # noqa: E402

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="生成拾页书店 legacy 合成数据库")
    parser.add_argument("--out", default=os.path.join(ROOT, "data", "legacy.sqlite"))
    args = parser.parse_args()
    stats = build_database(args.out)
    print(f"已生成 {args.out}: {stats}")
