import json
from pathlib import Path
import builtins

import monitor_instagram.cli as cli


def test_cli_no_command_returns_2(capsys):
    code = cli.cli([])
    captured = capsys.readouterr()
    assert code == 2
    assert "No command specified" in captured.err


def test_cli_run_invokes_main(monkeypatch, tmp_path):
    called = {"value": False}

    def fake_main():
        called["value"] = True
        return 0

    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"profiles": ["u1"], "categories": ["stories"]}), encoding="utf-8")

    monkeypatch.setattr("monitor_instagram.cli.main", fake_main)
    code = cli.cli(["run", "--config", str(cfg)])
    assert code == 0
    assert called["value"] is True


def test_cli_alert_preview_outputs_text(capsys):
    code = cli.cli(["alert-preview", "--lang", "en-US"])
    captured = capsys.readouterr()
    assert code == 0
    combined = (captured.out or "") + (captured.err or "")
    assert "alert" in combined.lower()


def test_cli_test_notify_uses_stub(monkeypatch, capsys):
    monkeypatch.setattr("monitor_instagram.alerts.send_test_notification", lambda: {"telegram": "ok", "smtp": "skipped"})
    # dotenv may not be installed; ensure load_dotenv exists
    class DummyDotenv:
        @staticmethod
        def load_dotenv():
            return None
    monkeypatch.setitem(cli.sys.modules, "dotenv", DummyDotenv)

    code = cli.cli(["test-notify"])
    captured = capsys.readouterr()
    assert code == 0
    combined = (captured.out or "") + (captured.err or "")
    assert "telegram" in combined.lower()


def test_cli_digest_when_missing(tmp_path, capsys):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"profiles": ["u1"], "categories": ["stories"], "state_dir": str(tmp_path / "state")}), encoding="utf-8")
    code = cli.cli(["digest", "--config", str(cfg)])
    captured = capsys.readouterr()
    assert code == 1
    assert "No local digest found" in captured.err


def test_cli_digest_when_present(tmp_path, capsys):
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    digest = state_dir / "last_daily_digest.txt"
    digest.write_text("Subject: test", encoding="utf-8")
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"profiles": ["u1"], "categories": ["stories"], "state_dir": str(state_dir)}), encoding="utf-8")

    code = cli.cli(["digest", "--config", str(cfg)])
    captured = capsys.readouterr()
    assert code == 0
    assert "Subject: test" in captured.out


def test_cli_status_text_path(monkeypatch, capsys):
    monkeypatch.setattr(cli, "build_status_snapshot", lambda config_path: {"k": "v"})
    monkeypatch.setattr(cli, "render_status_text", lambda snapshot: "STATUS-TEXT")
    code = cli.cli(["status", "--config", "x.json"])
    captured = capsys.readouterr()
    assert code == 0
    assert "STATUS-TEXT" in captured.out


def test_cli_test_notify_dotenv_importerror(monkeypatch, capsys):
    monkeypatch.setattr("monitor_instagram.alerts.send_test_notification", lambda: {"telegram": "ok"})

    monkeypatch.delitem(cli.sys.modules, "dotenv", raising=False)
    real_import = builtins.__import__

    class DummyDotenv:
        @staticmethod
        def load_dotenv():
            raise ImportError("no dotenv")

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "dotenv":
            return DummyDotenv
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    code = cli.cli(["test-notify"])
    captured = capsys.readouterr()
    assert code == 0
    assert "sending test notifications" in captured.out.lower()
