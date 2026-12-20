import re

from monitor_instagram.extractors.diagnostics import (
    _sanitize_diagnostic_url,
    format_provider_exception,
    format_provider_failure,
    sanitize_provider_message,
)


def test_sanitize_provider_message_removes_query_secrets_and_bounds_length():
    message = "failed https://example.test/path?token=secret csrf=hidden " + ("x" * 300)

    sanitized = sanitize_provider_message(message)

    assert "secret" not in sanitized
    assert "hidden" not in sanitized
    assert "https://example.test/path" in sanitized
    assert len(sanitized) == 240


def test_format_provider_exception_preserves_stage_and_exception_type():
    error = format_provider_exception("instasaved", "landing_request", TimeoutError("socket timeout token=secret"))

    assert "provider=instasaved" in error
    assert "stage=landing_request" in error
    assert "error_type=TimeoutError" in error
    assert "error=timeout" in error
    assert "secret" not in error


def test_format_provider_failure_preserves_not_found_classification():
    error = format_provider_failure("anonyig", "profile_lookup", "ProfileNotFound", "not_found", "removed")

    assert error == (
        "provider=anonyig stage=profile_lookup error_type=ProfileNotFound "
        "error=not_found message=removed"
    )


def test_sanitize_diagnostic_url_removes_query_string():
    match = next(iter(re.finditer(r"https?://[^\s]+", "https://example.test/path?sig=secret")))

    assert _sanitize_diagnostic_url(match) == "https://example.test/path"
