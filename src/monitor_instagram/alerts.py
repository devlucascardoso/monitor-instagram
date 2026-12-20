"""Alert decision logic for monitor-instagram.

This module contains the *rules* for severity ranking, quiet hours, channel
filtering, and alert definition templates.  The actual *sending* remains in
the PowerShell wrapper so that existing PS-based operation is not disrupted.
"""

from __future__ import annotations

SEVERITY_RANK = {"info": 1, "warning": 2, "critical": 3}
VALID_SEVERITIES = frozenset(SEVERITY_RANK.keys())


def normalize_severity(value: str | None, *, default: str = "warning") -> str:
    if not value or not isinstance(value, str):
        return default
    normalized = value.strip().lower()
    return normalized if normalized in VALID_SEVERITIES else default


def severity_rank(severity: str) -> int:
    return SEVERITY_RANK.get(normalize_severity(severity), 0)


def is_within_quiet_hours(
    *, enabled: bool, start_hour: int, end_hour: int, current_hour: int
) -> bool:
    if not enabled:
        return False
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= current_hour < end_hour
    # wrap around midnight (e.g. 23 -> 7)
    return current_hour >= start_hour or current_hour < end_hour


def channel_severity_allows(
    *, alert_severity: str, channel_min_severity: str
) -> bool:
    return severity_rank(alert_severity) >= severity_rank(channel_min_severity)


# ---------------------------------------------------------------------------
# Alert definition templates (i18n)
# ---------------------------------------------------------------------------

_ALERT_DEFINITIONS: dict[str, dict[str, dict]] = {
    "pt-BR": {
        "FALHA_EXECUCAO": {
            "severity": "critical",
            "title": "O programa parou com erro",
            "impact": "A coleta de agora não terminou.",
            "action": "Vale dar uma olhada ou pedir para eu verificar os logs.",
        },
        "RELATORIO_AUSENTE": {
            "severity": "critical",
            "title": "Coleta terminou sem salvar o resumo",
            "impact": "Não foi possível confirmar se baixou os arquivos.",
            "action": "Vale pedir para eu verificar o que aconteceu.",
        },
        "RELATORIO_INVALIDO": {
            "severity": "critical",
            "title": "Resumo da coleta corrompido",
            "impact": "Não deu para ler o resultado dessa coleta.",
            "action": "Vale pedir para eu verificar o arquivo de resumo.",
        },
        "DOWNLOADS_COM_FALHA": {
            "severity": "warning",
            "title": "Alguns arquivos não foram baixados",
            "impact": "Parte dos stories ou posts ficou para trás.",
            "action": "Na próxima rodada ele tenta de novo; se repetir, me avise.",
        },
        "PROFILE_STATUS_CRITICO": {
            "severity": "warning",
            "title": "Problema ao ler alguns perfis",
            "impact": "O site pode estar lento ou fora do ar para esses perfis.",
            "action": "Se continuar assim em outras rodadas, vale checar o site.",
        },
        "ZERO_EXTRACTED_CONSECUTIVO": {
            "severity": "warning",
            "title": "Várias coletas seguidas sem baixar nada",
            "impact": "Pode ser que o site tenha parado de funcionar de novo.",
            "action": "Me avise para eu testar o site e corrigir antes de perder conteúdo.",
        },
        "NOVOS_STORIES": {
            "severity": "info",
            "title": "Novos stories baixados",
            "impact": "Novos arquivos foram salvos na pasta downloads.",
            "action": "Nenhuma ação necessária.",
        },
    },
    "en-US": {
        "FALHA_EXECUCAO": {
            "severity": "critical",
            "title": "Execution failure",
            "impact": "Current job did not complete.",
            "action": "Check Python/Task Scheduler and rerun the job.",
        },
        "RELATORIO_AUSENTE": {
            "severity": "critical",
            "title": "Missing run report",
            "impact": "Execution finished without stories_run report.",
            "action": "Check write permissions in runs/logs and wrapper logs.",
        },
        "RELATORIO_INVALIDO": {
            "severity": "critical",
            "title": "Invalid run report",
            "impact": "Run report could not be parsed.",
            "action": "Inspect report JSON and rerun the job.",
        },
        "DOWNLOADS_COM_FALHA": {
            "severity": "warning",
            "title": "Download failures detected",
            "impact": "Some media may not have been saved.",
            "action": "Review failed_downloads and run a manual retry if needed.",
        },
        "PROFILE_STATUS_CRITICO": {
            "severity": "warning",
            "title": "Critical profile status",
            "impact": "At least one profile has unreliable extraction status.",
            "action": "Check profile_status/provider_statuses and validate username/providers.",
        },
        "ZERO_EXTRACTED_CONSECUTIVO": {
            "severity": "warning",
            "title": "Consecutive zero extraction streak",
            "impact": "Repeated zero-extracted runs increase story loss risk.",
            "action": "Validate provider health/connectivity and review threshold.",
        },
        "NOVOS_STORIES": {
            "severity": "info",
            "title": "New stories downloaded",
            "impact": "New stories were saved in this run.",
            "action": "Optional: review the downloads folder.",
        },
    },
}

_DEFAULT_ALERT_PT = {
    "severity": "warning",
    "title": "Alerta operacional",
    "impact": "A run registrou uma anomalia operacional.",
    "action": "Revise o log do wrapper e o relatorio da run.",
}
_DEFAULT_ALERT_EN = {
    "severity": "warning",
    "title": "Operational alert",
    "impact": "Run has an operational anomaly.",
    "action": "Review wrapper logs and run report.",
}


def normalize_language(value: str | None, *, default: str = "pt-BR") -> str:
    if not value or not isinstance(value, str):
        return default
    normalized = value.strip().lower()
    mapping = {"pt": "pt-BR", "pt-br": "pt-BR", "en": "en-US", "en-us": "en-US"}
    return mapping.get(normalized, default)


def get_alert_definition(reason: str, language: str = "pt-BR") -> dict:
    lang = normalize_language(language)
    normalized_reason = (reason or "UNKNOWN").strip().upper()
    templates = _ALERT_DEFINITIONS.get(lang, _ALERT_DEFINITIONS["pt-BR"])
    default = _DEFAULT_ALERT_EN if lang == "en-US" else _DEFAULT_ALERT_PT
    definition = dict(templates.get(normalized_reason, default))
    definition["reason"] = normalized_reason
    return definition


def build_aggregated_alert_payload(
    events: list[dict],
    *,
    language: str = "pt-BR",
    include_debug: bool = False,
) -> dict | None:
    if not events:
        return None

    lang = normalize_language(language)

    # Find highest severity
    highest_severity = "info"
    highest_rank = 0
    for event in events:
        rank = severity_rank(event.get("severity", "warning"))
        if rank > highest_rank:
            highest_rank = rank
            highest_severity = normalize_severity(event.get("severity", "warning"))

    severity_label = highest_severity
    event_count = len(events)

    if lang == "en-US":
        subject = f"[stories-job][{severity_label}] run-alerts"
    else:
        subject = f"[stories-job][{severity_label}] alertas-da-execucao"

    return {
        "subject": subject,
        "severity": highest_severity,
        "event_count": event_count,
        "include_debug": include_debug,
    }


# ---------------------------------------------------------------------------
# Alert preview (CLI)
# ---------------------------------------------------------------------------

_SEVERITY_EMOJI = {"critical": "\u274c", "warning": "\u26a0\ufe0f", "info": "\u2705"}


def render_alert_preview(language: str = "pt-BR") -> str:
    """Render a preview of all alert types for the given language."""
    lang = normalize_language(language)
    sep = "\u2500" * 40

    lines: list[str] = []
    lines.append(f"\U0001f514 Alert preview (language={lang})")
    lines.append(sep)

    templates = _ALERT_DEFINITIONS.get(lang, _ALERT_DEFINITIONS["pt-BR"])
    for reason, defn in templates.items():
        emoji = _SEVERITY_EMOJI.get(defn["severity"], "\u2753")
        lines.append(f"\n{emoji} [{defn['severity'].upper()}] {defn['title']}")
        lines.append(f"   Reason:  {reason}")
        lines.append(f"   Impact:  {defn['impact']}")
        lines.append(f"   Action:  {defn['action']}")

    lines.append(f"\n{sep}")
    lines.append(f"Total: {len(templates)} alert types defined for {lang}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Test notification (CLI)
# ---------------------------------------------------------------------------

def send_test_notification() -> dict[str, str]:
    """Send a test notification via configured channels. Returns status per channel."""
    import os

    results: dict[str, str] = {}

    # Telegram
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat_id:
        try:
            import requests
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            resp = requests.post(url, json={
                "chat_id": chat_id,
                "text": "\U0001f4e1 [monitor-instagram] Test notification — your Telegram setup is working!",
                "parse_mode": "HTML",
            }, timeout=15)
            if resp.ok:
                results["telegram"] = "ok"
            else:
                results["telegram"] = f"error: HTTP {resp.status_code} — {resp.text[:100]}"
        except Exception as exc:
            results["telegram"] = f"error: {exc}"
    else:
        results["telegram"] = "skipped (TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set)"

    # SMTP
    smtp_host = os.environ.get("SMTP_HOST", "").strip()
    smtp_from = os.environ.get("SMTP_FROM", "").strip()
    smtp_to = os.environ.get("SMTP_TO", "").strip()
    if smtp_host and smtp_from and smtp_to:
        try:
            import smtplib
            from email.message import EmailMessage

            port = int(os.environ.get("SMTP_PORT", "587"))
            user = os.environ.get("SMTP_USER", "").strip()
            password = os.environ.get("SMTP_PASS", "").strip()
            use_ssl = os.environ.get("SMTP_USE_SSL", "true").strip().lower() in ("true", "1", "yes")

            msg = EmailMessage()
            msg["Subject"] = "[monitor-instagram] Test notification"
            msg["From"] = smtp_from
            msg["To"] = smtp_to
            msg.set_content("This is a test notification from monitor-instagram. Your SMTP setup is working!")

            if use_ssl:
                server = smtplib.SMTP_SSL(smtp_host, port, timeout=15)
            else:
                server = smtplib.SMTP(smtp_host, port, timeout=15)
                server.starttls()

            if user and password:
                server.login(user, password)
            server.send_message(msg)
            server.quit()
            results["smtp"] = "ok"
        except Exception as exc:
            results["smtp"] = f"error: {exc}"
    else:
        results["smtp"] = "skipped (SMTP_HOST, SMTP_FROM, or SMTP_TO not set)"

    return results

