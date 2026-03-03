import runpy


def test_module_main_delegates_to_cli(monkeypatch):
    import monitor_instagram.cli as cli

    monkeypatch.setattr(cli, "cli", lambda argv=None: 7)

    try:
        runpy.run_module("monitor_instagram", run_name="__main__")
        raise AssertionError("expected SystemExit")
    except SystemExit as exc:
        assert exc.code == 7
