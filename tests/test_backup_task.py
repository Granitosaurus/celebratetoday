"""`invoke backup`: what goes off-site, and when."""

import pytest
from invoke import MockContext, Result

import tasks


def _commands(monkeypatch, remote):
    if remote is None:
        monkeypatch.delenv("BACKUP_RCLONE_REMOTE", raising=False)
    else:
        monkeypatch.setenv("BACKUP_RCLONE_REMOTE", remote)
    c = MockContext(run=Result(), repeat=True)
    tasks.backup(c)
    return [call.args[0] for call in c.run.call_args_list]


@pytest.mark.parametrize("remote", [None, ""])
def test_no_remote_stays_local(monkeypatch, remote):
    assert not any("rclone" in cmd for cmd in _commands(monkeypatch, remote))


@pytest.mark.parametrize(
    ("remote", "dest"),
    [("ct-offsite:", "ct-offsite:backups/daily"), ("b2:bucket/ct", "b2:bucket/ct/backups/daily")],
)
def test_only_daily_snapshots_go_offsite(monkeypatch, remote, dest):
    (cmd,) = [c for c in _commands(monkeypatch, remote) if "rclone" in c]
    assert "--immutable" in cmd and f" data/backups/daily {dest} " in cmd
