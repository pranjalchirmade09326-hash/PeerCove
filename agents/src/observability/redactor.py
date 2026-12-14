"""
PII Sanitization & Redaction Interceptor.
Scrubs PII patterns from operational logs and telemetry spans prior to export.
"""
import logging
import re
from typing import Any, Dict


class PIIRedactor:
    """
    Scrubs PII patterns from operational logs and telemetry spans prior to export.
    """

    EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
    PHONE_REGEX = re.compile(
        r"\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"
    )
    SSN_ID_REGEX = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")

    @classmethod
    def redact_text(cls, text: str) -> str:
        if not text:
            return ""
        sanitized = cls.EMAIL_REGEX.sub("[EMAIL_REDACTED]", text)
        sanitized = cls.PHONE_REGEX.sub("[PHONE_REDACTED]", sanitized)
        sanitized = cls.SSN_ID_REGEX.sub("[ID_REDACTED]", sanitized)
        return sanitized

    @classmethod
    def contains_pii(cls, text: str) -> bool:
        if not text:
            return False
        return bool(
            cls.EMAIL_REGEX.search(text)
            or cls.PHONE_REGEX.search(text)
            or cls.SSN_ID_REGEX.search(text)
        )

    @classmethod
    def redact_dict(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Recursively redacts string values inside a dictionary."""
        sanitized: Dict[str, Any] = {}
        for key, value in payload.items():
            if isinstance(value, str):
                sanitized[key] = cls.redact_text(value)
            elif isinstance(value, dict):
                sanitized[key] = cls.redact_dict(value)
            elif isinstance(value, list):
                sanitized[key] = [
                    cls.redact_text(v)
                    if isinstance(v, str)
                    else cls.redact_dict(v)
                    if isinstance(v, dict)
                    else v
                    for v in value
                ]
            else:
                sanitized[key] = value
        return sanitized


class PIIRedactingFilter(logging.Filter):
    """Logging filter that scrubs PII from operational log messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = PIIRedactor.redact_text(record.msg)
        if record.args:
            if isinstance(record.args, tuple):
                record.args = tuple(
                    PIIRedactor.redact_text(a) if isinstance(a, str) else a
                    for a in record.args
                )
            elif isinstance(record.args, dict):
                record.args = PIIRedactor.redact_dict(record.args)
        return True
