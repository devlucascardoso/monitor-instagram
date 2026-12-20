import re
from urllib.parse import urlsplit, urlunsplit


MAX_DIAGNOSTIC_MESSAGE_LENGTH = 240
URL_PATTERN = re.compile(r"https?://[^\s'\"]+")
SECRET_PATTERN = re.compile(r"(?i)(csrf|token|signature|sig)=([^\s&,;]+)")


def sanitize_provider_message(value: object) -> str:
    """Remove volatile secrets and bound provider diagnostics.

    Example: sanitize_provider_message("failed https://host/path?token=x")
    """
    normalized = " ".join(str(value).split())
    without_queries = URL_PATTERN.sub(_sanitize_diagnostic_url, normalized)
    without_secrets = SECRET_PATTERN.sub(r"\1=[redacted]", without_queries)
    return without_secrets[:MAX_DIAGNOSTIC_MESSAGE_LENGTH] or "empty message"


def format_provider_exception(provider: str, stage: str, exc: BaseException) -> str:
    """Describe a provider exception without leaking request credentials.

    Example: format_provider_exception("site", "landing", TimeoutError("timeout"))
    """
    error_kind = "timeout" if "timeout" in type(exc).__name__.lower() else "technical_failure"
    message = sanitize_provider_message(exc)
    return f"provider={provider} stage={stage} error_type={type(exc).__name__} error={error_kind} message={message}"


def format_provider_failure(provider: str, stage: str, error_type: str, error: str, message: object) -> str:
    """Describe an expected provider failure with a stable classification.

    Example: format_provider_failure("site", "lookup", "ProfileNotFound", "not_found", "missing")
    """
    safe_message = sanitize_provider_message(message)
    return f"provider={provider} stage={stage} error_type={error_type} error={error} message={safe_message}"


def _sanitize_diagnostic_url(match: re.Match[str]) -> str:
    url = match.group(0)
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[invalid-url]"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
