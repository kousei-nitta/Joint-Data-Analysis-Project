"""Offline tests for the local one-click launcher. All IDs are fictional."""

from __future__ import annotations

import subprocess

import pytest

from scripts import launch_app

ID = "A" * 20
OTHER_ID = "B" * 20


@pytest.mark.parametrize(
    "raw", [ID, f"  {ID}  ", f"https://docs.google.com/spreadsheets/d/{ID}/edit?usp=sharing#gid=0"]
)
def test_parse_valid_sheet_id(raw):
    assert launch_app.parse_sheet_id(raw) == ID


@pytest.mark.parametrize(
    "raw",
    [
        "too-short",
        f"https://docs.google.com.evil/spreadsheets/d/{ID}/edit",
        f"http://docs.google.com/spreadsheets/d/{ID}/edit",
        f"https://docs.google.com@evil.example/spreadsheets/d/{ID}/edit",
        f"https://docs.google.com/document/d/{ID}/edit",
        "",
    ],
)
def test_parse_invalid_sheet_id(raw):
    with pytest.raises(ValueError, match="URLまたはID"):
        launch_app.parse_sheet_id(raw)


def test_first_run_saves_only_id_then_no_prompt(tmp_path, monkeypatch):
    config = tmp_path / "local" / "sheet_id.txt"
    answers = iter(["invalid", f"https://docs.google.com/spreadsheets/d/{ID}/edit"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert launch_app.resolve_sheet_id(config, {}, configure=False, demo=False) == ID
    assert config.read_text(encoding="utf-8") == ID + "\n"
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected prompt"))
    assert launch_app.resolve_sheet_id(config, {}, configure=False, demo=False) == ID
    assert list(config.parent.iterdir()) == [config]


def test_env_priority_reconfigure_and_demo(tmp_path, monkeypatch):
    config = tmp_path / "sheet_id.txt"
    launch_app.save_sheet_id(config, ID)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("Unexpected prompt"))
    assert (
        launch_app.resolve_sheet_id(
            config, {"GOOGLE_SHEET_ID": OTHER_ID}, configure=False, demo=False
        )
        == OTHER_ID
    )
    assert (
        launch_app.resolve_sheet_id(
            config, {"GOOGLE_SHEET_ID": OTHER_ID}, configure=False, demo=True
        )
        is None
    )
    assert config.read_text(encoding="utf-8") == ID + "\n"
    monkeypatch.setattr("builtins.input", lambda _: OTHER_ID)
    assert launch_app.resolve_sheet_id(config, {}, configure=True, demo=False) == OTHER_ID
    assert config.read_text(encoding="utf-8") == OTHER_ID + "\n"


def test_blank_or_unavailable_input_does_not_create_config(tmp_path, monkeypatch):
    config = tmp_path / "sheet_id.txt"
    monkeypatch.setattr("builtins.input", lambda _: "")
    assert launch_app.resolve_sheet_id(config, {}, configure=False, demo=False) is None
    assert not config.exists()

    def unavailable(_):
        raise EOFError

    monkeypatch.setattr("builtins.input", unavailable)
    with pytest.raises(ValueError, match="入力できません"):
        launch_app.resolve_sheet_id(config, {}, configure=False, demo=False)
    assert not config.exists()


def test_invalid_config_or_environment_is_explicit(tmp_path):
    config = tmp_path / "sheet_id.txt"
    config.write_text("invalid", encoding="utf-8")
    with pytest.raises(ValueError):
        launch_app.resolve_sheet_id(config, {}, configure=False, demo=False)
    launch_app.save_sheet_id(config, ID)
    with pytest.raises(ValueError):
        launch_app.resolve_sheet_id(
            config, {"GOOGLE_SHEET_ID": "invalid"}, configure=False, demo=False
        )


@pytest.mark.parametrize("sheet_id", [ID, None])
def test_launch_is_local_and_does_not_modify_parent_environment(monkeypatch, sheet_id):
    captured = {}
    env = {"GOOGLE_SHEET_ID": OTHER_ID, "GOOGLE_APPLICATION_CREDENTIALS": "existing-test-path"}
    original = env.copy()

    def run(args, **kwargs):
        captured.update(args=args, **kwargs)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(launch_app.subprocess, "run", run)
    assert launch_app.launch(sheet_id, env) == 0
    assert env == original
    assert captured["cwd"] == launch_app.ROOT
    assert "--server.address=127.0.0.1" in captured["args"]
    assert "--server.port=8501" in captured["args"]
    assert "--server.headless=false" in captured["args"]
    assert "--server.showEmailPrompt=false" in captured["args"]
    assert captured["env"].get("GOOGLE_SHEET_ID") == sheet_id
    assert captured["env"]["PRICE_VIEWER_DEFAULT_SOURCE"] == ("sheet" if sheet_id else "demo")
    assert captured["env"]["GOOGLE_APPLICATION_CREDENTIALS"] == "existing-test-path"
    assert ID not in captured["args"] and OTHER_ID not in captured["args"]


def test_launch_returns_errors_and_handles_ctrl_c(monkeypatch):
    monkeypatch.setattr(
        launch_app.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 1)
    )
    assert launch_app.launch(None, {}) == 1

    def interrupt(*a, **kw):
        raise KeyboardInterrupt

    monkeypatch.setattr(launch_app.subprocess, "run", interrupt)
    assert launch_app.launch(None, {}) == 0
