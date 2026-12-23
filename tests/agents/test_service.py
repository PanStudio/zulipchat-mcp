"""The bridge as a background service, and `add` reaching the running bridge."""

from __future__ import annotations

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from zulipchat_mcp.agents import cli, service


@pytest.fixture
def systemd(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("PATH", "/home/me/.nvm/bin:/usr/bin")
    calls: list[tuple[str, ...]] = []

    def run(*argv: str) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "active", "")

    monkeypatch.setattr(service, "_run", run)
    return calls


def test_install_writes_a_unit_with_the_shell_path_and_starts_it(systemd, tmp_path):
    note = service.install()
    unit = (tmp_path / "config/systemd/user/zulipchat-mcp-agents.service").read_text()
    assert f"ExecStart={sys.executable} -m zulipchat_mcp.agents.cli run" in unit
    # Node agents (#!/usr/bin/env node) need the shell's PATH under systemd.
    assert 'Environment="PATH=/home/me/.nvm/bin:/usr/bin"' in unit
    assert "RestartPreventExitStatus=78" in unit and "KillMode=mixed" in unit
    assert systemd == [
        ("systemctl", "--user", "daemon-reload"),
        ("systemctl", "--user", "enable", "zulipchat-mcp-agents"),
        ("systemctl", "--user", "restart", "zulipchat-mcp-agents"),
    ]
    assert "starts at login" in note and service.installed()
    assert "removed" in service.uninstall() and not service.installed()


def test_a_uvx_environment_is_refused(systemd, monkeypatch):
    monkeypatch.setattr(sys, "prefix", "/home/me/.cache/uv/archive-v0/aqP2/")
    with pytest.raises(service.ServiceError, match="uv tool install"):
        service.install()
    assert systemd == []


def test_launchd_plist_keeps_the_bridge_alive_with_the_shell_path():
    plist = plistlib.loads(service.render_launchd(["/py", "-m", "x", "run"], "/a:/b"))
    assert plist["Label"] == "io.github.panmorphic.zulipchat-mcp-agents"
    assert plist["ProgramArguments"] == ["/py", "-m", "x", "run"]
    assert plist["EnvironmentVariables"] == {"PATH": "/a:/b"}
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] == {"SuccessfulExit": False}


FAKE_LAUNCHCTL = """#!/bin/sh
# Loaded services are files in $FAKE_LAUNCHD; `stuck` makes bootout fail.
echo "$@" >> "$FAKE_LAUNCHD/calls"
verb=$1
case $verb in
  bootstrap) touch "$FAKE_LAUNCHD/$(basename "$3" .plist)"; exit 0 ;;
  kickstart) name=${3##*/} ;;
  *) name=${2##*/} ;;
esac
[ -e "$FAKE_LAUNCHD/$name" ] || { echo "Could not find service" >&2; exit 113; }
[ "$verb" != bootout ] || [ -e "$FAKE_LAUNCHD/stuck" ] || rm "$FAKE_LAUNCHD/$name"
"""


@pytest.fixture
def launchd(monkeypatch, tmp_path):
    """macOS with a fake launchctl; returns install(label) and loaded()."""
    state, tools = tmp_path / "launchd", tmp_path / "bin"
    state.mkdir()
    tools.mkdir()
    (tools / "launchctl").write_text(FAKE_LAUNCHCTL)
    (tools / "launchctl").chmod(0o755)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(service.time, "sleep", lambda _: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FAKE_LAUNCHD", str(state))
    monkeypatch.setenv("PATH", f"{tools}:/usr/bin:/bin")
    agents = tmp_path / "Library/LaunchAgents"
    agents.mkdir(parents=True)

    class Mac:
        directory = state

        def add(self, label):
            (agents / f"{label}.plist").write_text("old")
            (state / label).touch()

        def loaded(self):
            return sorted(p.name for p in state.glob("io.github.*"))

        def plists(self):
            return sorted(p.stem for p in agents.iterdir())

        def calls(self):
            return (state / "calls").read_text()

    return Mac()


@pytest.mark.parametrize(
    "old", [(), service.OLD_LABELS[:1], service.OLD_LABELS[1:], service.OLD_LABELS]
)
def test_macos_install_replaces_a_service_under_an_older_label(launchd, old):
    for label in old:
        launchd.add(label)
    note = service.install()
    assert launchd.loaded() == launchd.plists() == [service.LABEL]
    assert note.count("Replaced the older service") == len(old)
    service.install()  # again, over itself
    assert launchd.loaded() == launchd.plists() == [service.LABEL]


@pytest.mark.parametrize("label", [service.LABEL, *service.OLD_LABELS])
def test_macos_commands_find_the_service_under_any_label(launchd, label):
    assert service.status()[0] == 1 and "No service" in service.uninstall()
    launchd.add(label)
    assert service.installed() and service.status()[0] == 0
    service.restart()
    assert f"kickstart -k gui/{service.os.getuid()}/{label}" in launchd.calls()
    assert label in service.uninstall()
    assert launchd.loaded() == launchd.plists() == [] and not service.installed()


def test_macos_keeps_the_file_of_a_service_that_will_not_stop(launchd):
    old = service.OLD_LABELS[0]
    launchd.add(old)
    (launchd.directory / "stuck").touch()
    with pytest.raises(service.ServiceError, match="still running"):
        service.install()
    assert launchd.loaded() == launchd.plists() == [old]


def test_other_platforms_are_told_to_keep_run_open(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert not service.installed()
    with pytest.raises(service.ServiceError, match="run"):
        service.install()


def test_add_restarts_an_installed_bridge(systemd, monkeypatch, tmp_path, capsys):
    service.unit_path().parent.mkdir(parents=True)
    service.unit_path().write_text("[Unit]\n")
    bot = tmp_path / "bot.zuliprc"
    bot.write_text("[api]\nemail=b@x\nkey=k\nsite=https://x\n")
    status = cli.main(
        ["add", "pancode", "--bot-zuliprc", str(bot), "--cwd", str(tmp_path)]
    )
    assert status == 0
    assert ("systemctl", "--user", "restart", "zulipchat-mcp-agents") in systemd
    assert "Restarted the bridge" in capsys.readouterr().out


def test_add_creates_the_bot_with_the_default_zuliprc(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(cli, "DEFAULT_ZULIPRC", tmp_path / "missing")
    assert cli.main(["add", "claude", "--cwd", str(tmp_path)]) == 1
    assert "Download your zuliprc" in capsys.readouterr().err
    assert not (tmp_path / "config/zulipchat-mcp/agents/claude.toml").exists()


def test_service_install_needs_an_agent(systemd, capsys):
    assert cli.main(["service", "install"]) == 1
    assert "add one first" in capsys.readouterr().err
    assert systemd == []
    assert not Path(service.unit_path()).exists()
