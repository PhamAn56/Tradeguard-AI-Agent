"""Compatibility re-export of canonical StopReason from app.schemas.stop_reasons (REL-03A)."""

from app.schemas.stop_reasons import ABNORMAL, StopReason

__all__ = ["ABNORMAL", "StopReason"]
