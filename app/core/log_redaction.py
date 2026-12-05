"""Keep API keys out of every log line.

The official law API takes its key in the query string (`OC=...`), and httpx logs each request URL at INFO. The web
service's log and an MCP client's log of this server's stderr would then hold the key. The filter rewrites a
record's message with the key replaced before any handler formats it; the same rule as law.history_parser.redact.
"""
import logging
import re

_QUERY_KEY = re.compile(r"(?i)(\b(?:OC|serviceKey|api_key|apikey)=)[^&\s<>\"']+")


def redact(text: str) -> str:
    return _QUERY_KEY.sub(r"\1[REDACTED]", text)


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


def install() -> None:
    """Attach the filter to every handler of the root logger (call after logging is configured)."""
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactSecrets) for f in handler.filters):
            handler.addFilter(RedactSecrets())
