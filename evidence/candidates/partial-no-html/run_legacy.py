"""启动 legacy Flask 应用（开发用）。

    python run_legacy.py                 # 默认 127.0.0.1:5000，数据库 data/legacy.sqlite
    LEGACY_DB_PATH=/tmp/x.sqlite python run_legacy.py
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from legacy_app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    app.run(host=host, port=port, threaded=True, debug=False)
