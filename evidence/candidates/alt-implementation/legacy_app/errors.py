"""统一业务错误类型。"""
from __future__ import annotations

from typing import Any


class ApiError(Exception):
    """携带 HTTP 状态码、机器可读错误码与可选 details 的业务错误。"""

    def __init__(self, status: int, code: str, message: str, details: Any = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details
