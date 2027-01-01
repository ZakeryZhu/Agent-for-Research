"""DSH permission settings only use throwaway homes here."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
import zstandard

from zotero_research import (
    deepseek_defaults as native,
    deepseek_session as dsh,
    client_settings as settings,
)
from zotero_research.client_process import ClientError


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("DSH_HOME", str(tmp_path / "harness"))
    monkeypatch.delenv("DSH_PERMISSION_MODE", raising=False)
    monkeypatch.setattr(
        settings,
        "executable",
        lambda k, p: "DeepSeek Harness.exe" if k == "deepseek" else None,
    )
    p = native.profile()
    p.parent.mkdir(parents=True)
    p.write_bytes(b"# test\r\n- id: ui-chat\r\n  config:\r\n    untouched: true\r\n")
    return p


def test_desktop_migration_uses_live_default_not_legacy_grant(home, tmp_path):
    local = tmp_path / "clients.json"
    legacy = {
        "clients": {
            "deepseek": {
                "permission_mode": "full",
                "permission_revision": 7,
                "model": "saved",
            }
        }
    }
    local.write_text(json.dumps(legacy))
    row = settings.public(tmp_path)["clients"]["deepseek"]
    assert row["permission_mode"] == "workspace-write"
    assert row["permission_revision"] == 7 and row["model"] == "saved"
    assert "follow" not in row["permission_modes"]
    assert json.loads(local.read_text()) == legacy
    native.update("read-only", native.current()[1], False)
    assert (
        settings.public(tmp_path)["clients"]["deepseek"]["permission_mode"]
        == "read-only"
    )
    assert json.loads(local.read_text()) == legacy


def test_two_zotero_libraries_share_new_chat_default_without_rebinding_sessions(
    home, tmp_path
):
    profiles = [tmp_path / name for name in ["z8", "z10"]]
    for p in profiles:
        p.mkdir()

    def state(p):
        return settings.public(p)["clients"]["deepseek"]

    def save(p, mode, revision, confirm=False):
        settings.save(
            p,
            {
                "clients": {
                    "deepseek": {
                        "permission_mode": mode,
                        "desktop_permission_revision": revision,
                        "change_desktop_default": True,
                        "confirm_full_access": confirm,
                    }
                }
            },
        )

    a, b = profiles
    row = state(a)
    old = home.read_bytes()
    assert row["permission_modes"] == [
        "read-only",
        "workspace-write",
        "danger-full-access",
    ]
    assert row["permission_mode"] == "workspace-write"
    rev = row["desktop_permission_revision"]
    with pytest.raises(ClientError, match="确认"):
        save(a, "danger-full-access", rev)
    assert home.read_bytes() == old
    prev = settings.permission_scope(settings.read(a)["clients"]["deepseek"])
    save(a, "danger-full-access", rev, True)
    assert state(b)["permission_mode"] == "danger-full-access"
    assert settings.permission_scope(settings.read(a)["clients"]["deepseek"]) == prev
    assert home.read_bytes().startswith(old)
    cfg = yaml.safe_load(home.read_text("utf8"))[1]["config"]
    assert set(cfg["presets"]) == set(native.MODES_DSH)
    assert cfg["presets"]["read-only"]["approval"] == "ask"
    assert cfg["presets"]["danger-full-access"]["approval"] == "never"
    with pytest.raises(ClientError, match="刷新"):
        save(b, "read-only", rev)
    value = home.read_bytes().replace(
        b"defaultPreset: danger-full-access", b"defaultPreset: read-only"
    )
    home.write_bytes(value)
    assert state(a)["permission_mode"] == "read-only"
    settings.save(
        a,
        {
            "clients": {
                "deepseek": {
                    "desktop_permission_revision": rev,
                    "permission_mode": "workspace-write",
                    "model": "test",
                }
            }
        },
    )
    assert home.read_bytes() == value
    save(b, "workspace-write", state(b)["desktop_permission_revision"])
    assert state(a)[
        "permission_mode"
    ] == "workspace-write" and home.read_bytes().startswith(old)


@pytest.mark.parametrize(
    "seed",
    [
        b"- id: permission\n  config:\n    presets:\n      read-only:\n        sandbox: read-only\n        approval: ask\n",
        b'- id: permission\n  config:\n    defaultPreset: "workspace-write" # leave comment\n',
        b"# empty\n",
        b"[]\n",
        b'- id: existing\n  config:\n    expr: !!js "process.platform"\n',
    ],
)
def test_native_profile_variations(home, seed):
    home.write_bytes(seed)
    before, rev = native.current()
    change = native.update("read-only", rev, False)
    assert before == "workspace-write" and native.current()[0] == "read-only"
    native.rollback(change)
    assert home.read_bytes() == seed


def test_conflicts_and_failed_plugin_save_restore_profile(home, tmp_path, monkeypatch):
    original = home.read_bytes()
    rev = native.current()[1]

    def broken(*args):
        raise OSError("unavailable")

    monkeypatch.setattr(settings, "atomic_json", broken)
    with pytest.raises(OSError):
        settings.save(
            tmp_path,
            {
                "clients": {
                    "deepseek": dict(
                        desktop_permission_revision=rev,
                        permission_mode="read-only",
                        change_desktop_default=True,
                    )
                }
            },
        )
    assert home.read_bytes() == original
    (home.parents[2] / "cordis.patch.yml").write_bytes(
        b"- id: permission\n  config:\n    defaultPreset: read-only\n"
    )
    mode, rev = native.current()
    assert mode == "read-only"
    with pytest.raises(ClientError):
        native.update("workspace-write", rev, False)
    assert original == home.read_bytes()


def event(kind, **kwargs):
    return (
        json.dumps({"type": kind, "data": kwargs}, separators=(",", ":")) + "\n"
    ).encode()


@pytest.mark.parametrize("visible", [True, False])
def test_external_mode_change_and_stale_workspace_are_detected(home, tmp_path, visible):
    cwd = dsh.workspace(tmp_path, "conv")
    sid = str(uuid4())
    assert dsh.saved_mode(cwd, visible, sid) is None
    folder = dsh.store_root(cwd, visible) / ("test-" + cwd.name) / sid
    import os

    if os.name == "nt":
        folder = Path("\\\\?\\" + str(folder))
    folder.mkdir(parents=True)
    f = folder / "session.v4.jsonl.zstd"
    compress = zstandard.ZstdCompressor().compress
    head = (json.dumps({"id": sid, "cwd": str(cwd)}) + "\n").encode()
    f.write_bytes(
        compress(
            head
            + event("permission/preset", preset="read-only")
            + event("sandbox/mode", mode="read-only")
            + event("approval/policy", policy="ask")
        )
    )
    assert dsh.saved_mode(cwd, visible, sid) == "read-only"
    with f.open("ab") as out:
        out.write(
            compress(
                event("permission/preset", preset="danger-full-access")
                + event("sandbox/mode", mode="danger-full-access")
                + event("approval/policy", policy="never")
            )
        )
    assert dsh.saved_mode(cwd, visible, sid) == "danger-full-access"
    with f.open("ab") as out:
        out.write(compress(event("approval/policy", policy="ask")))
    assert dsh.saved_mode(cwd, visible, sid) == "custom"
    f.write_bytes(compress(head.replace(b"client-workspaces", b"wrong-workspace")))
    assert dsh.saved_mode(cwd, visible, sid) is None
    assert dsh.saved_mode(cwd, visible, "../escape") is None
