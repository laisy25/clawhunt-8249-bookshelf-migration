"""拾页书店 · 订单与库存系统（legacy Flask 单体）。

行为契约：所有金额以「分」为单位的整数存储与计算；时间以 Asia/Shanghai 本地时间
的无时区字符串（YYYY-MM-DD HH:MM:SS）存储；JSON 错误统一为
{"error": {"code": "...", "message": "...", "details": {...}}}。
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Flask, g, jsonify, render_template, request

from .db import close_db, connect, init_db, now_local
from .errors import ApiError

TZ = ZoneInfo("Asia/Shanghai")


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["JSON_AS_ASCII"] = False
    app.config["TEMPLATES_AUTO_RELOAD"] = True

    @app.before_request
    def _open_db() -> None:
        if request.path.startswith("/static/"):
            return
        g.db = connect()

    @app.teardown_appcontext
    def _close_db(_exc) -> None:
        close_db()

    # ---- 模板过滤器 -----------------------------------------------------
    @app.template_filter("yuan")
    def _yuan(cents) -> str:
        cents = int(cents or 0)
        sign = "-" if cents < 0 else ""
        cents = abs(cents)
        return f"{sign}¥{cents // 100}.{cents % 100:02d}"

    @app.template_filter("dt")
    def _dt(value) -> str:
        return value or "—"

    @app.template_filter("status_label")
    def _status_label(status) -> str:
        return {
            "pending_payment": "待支付",
            "paid": "已支付",
            "shipped": "已发货",
            "completed": "已完成",
            "cancelled": "已取消",
            "refunded": "已退款",
        }.get(status, status)

    # ---- 错误处理 -------------------------------------------------------
    def _wants_json() -> bool:
        return request.path.startswith("/api/") or request.path == "/healthz"

    @app.errorhandler(ApiError)
    def _handle_api_error(err: ApiError):
        payload = {"code": err.code, "message": err.message}
        if err.details is not None:
            payload["details"] = err.details
        if _wants_json():
            return jsonify({"error": payload}), err.status
        return render_template("error.html", error=payload), err.status

    @app.errorhandler(404)
    def _handle_404(_err):
        payload = {"code": "not_found", "message": "页面或接口不存在"}
        if _wants_json():
            return jsonify({"error": payload}), 404
        return render_template("error.html", error=payload), 404

    @app.errorhandler(405)
    def _handle_405(_err):
        payload = {"code": "method_not_allowed", "message": "请求方法不被允许"}
        if _wants_json():
            return jsonify({"error": payload}), 405
        return render_template("error.html", error=payload), 405

    @app.errorhandler(500)
    def _handle_500(_err):
        payload = {"code": "internal_error", "message": "服务内部错误"}
        if _wants_json():
            return jsonify({"error": payload}), 500
        return render_template("error.html", error=payload), 500

    # ---- 蓝图 -----------------------------------------------------------
    from .api import bp as api_bp
    from .web import bp as web_bp

    app.register_blueprint(api_bp)
    app.register_blueprint(web_bp)

    return app
