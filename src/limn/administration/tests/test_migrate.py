"""`limn migrate`: moving instances from the old pin-viewer install to Limn, in a sandbox.

This file and src/limn/administration/migrate.py are the only places allowed to use the old name.
"""

import errno
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from limn.administration import migrate

from helpers_crash import Flushes

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"

A_ENV = """# pin-viewer@paper-a — A-DEMO manuscript
# Not sourced by a shell. See the pin-viewer README.
LABEL=A-DEMO
MANUSCRIPT={ms}
DOCS="ms=본문:main.tex;hl=하이라이트:hl.tex"
PORT={port_a}
TS_PORT=18004
STATE_DIR={legacy_state}
GIT_PULL=1
EXTRA_ARGS=--no-build
"""
B_ENV = """# pin-viewer@paper-b — `pin-viewer add` wrote this on 2026-09-23.
LABEL=Long-DemoPaper1
MANUSCRIPT={ms}
MAIN=main.tex
PORT={port_b}
TS_PORT=18005
STATE_DIR={old_root}/paper-b
GIT_PULL=1
EXTRA_ARGS=--no-build
"""
C_ENV = """LABEL=paper-c
MANUSCRIPT={ms}
MAIN=main.tex
PORT=19107
TS_PORT=19007
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def box(tmp_path):
    home = tmp_path / "home"
    cfg, data = home / ".config", home / ".local" / "share"
    ms = tmp_path / "paper"
    ms.mkdir(parents=True)
    (ms / "main.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}\n")
    (ms / "hl.tex").write_text("\\documentclass{article}\\begin{document}h\\end{document}\n")
    old_cfg, old_root = cfg / "pin-viewer", data / "pin-viewer"
    old_cfg.mkdir(parents=True)
    legacy_state = data / "paper-a-pin"  # a state dir outside the old data root
    for d in (legacy_state, old_root / "paper-b", old_root / "paper-c", old_root / "app", old_root / "app.prev"):
        d.mkdir(parents=True)
    (legacy_state / "pins.jsonl").write_text('{"id": 1}\n')
    (old_root / "paper-b" / "pins.jsonl").write_text('{"id": 2}\n')
    # paper-a's config is a symlink into a separately versioned directory (as on the live host).
    repo = tmp_path / "configs-repo"
    repo.mkdir()
    fmt = dict(ms=ms, legacy_state=legacy_state, old_root=old_root, port_a=free_port(), port_b=free_port())
    (repo / "paper-a.env").write_text(A_ENV.format(**fmt))
    os.symlink(repo / "paper-a.env", old_cfg / "paper-a.env")
    (old_cfg / "paper-b.env").write_text(B_ENV.format(**fmt))
    (old_cfg / "paper-c.env").write_text(C_ENV.format(**fmt))
    # systemctl stub: every unit is inactive unless listed in STUB_ACTIVE.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "systemctl").write_text(
        '#!/usr/bin/env bash\nfor u in $STUB_ACTIVE; do [[ " $* " == *" $u "* ]] && '
        "{ echo active; exit 0; }; done\necho inactive; exit 3\n"
    )
    (bindir / "systemctl").chmod(0o755)
    env = dict(
        os.environ,
        HOME=str(home),
        XDG_CONFIG_HOME=str(cfg),
        XDG_DATA_HOME=str(data),
        PATH="%s:%s" % (bindir, os.environ.get("PATH", "")),
        PYTHONPATH=str(SRC),
        STUB_ACTIVE="",
    )
    env.pop("LIMN_CONFIG_DIR", None)
    env.pop("LIMN_DATA_ROOT", None)

    def run(*args, **extra):
        e = dict(env, **extra)
        return subprocess.run(
            [sys.executable, "-m", "limn", *args], capture_output=True, text=True, timeout=60, env=e, check=False
        )

    def snapshot():
        return {
            p: (p.read_bytes() if p.is_file() else None) for p in sorted(tmp_path.rglob("*")) if "bin" not in p.parts
        }

    return dict(
        run=run,
        cfg=cfg,
        data=data,
        old_cfg=old_cfg,
        old_root=old_root,
        legacy_state=legacy_state,
        repo=repo,
        env=env,
        snapshot=snapshot,
        tmp=tmp_path,
        fmt=fmt,
    )


def read_env(p):
    out = {}
    for ln in p.read_text().splitlines():
        if "=" in ln and not ln.startswith("#"):
            k, v = ln.split("=", 1)
            out[k] = v.strip('"')
    return out


def test_dry_run_writes_nothing_and_shows_the_plan(box):
    before = box["snapshot"]()
    r = box["run"]("migrate", "--dry-run")
    assert r.returncode == 0, r.stderr
    assert box["snapshot"]() == before
    assert not (box["cfg"] / "limn").exists()
    for n in ("paper-a", "paper-b", "paper-c"):
        assert "[%s]" % n in r.stdout
        assert "systemctl --user disable --now pin-viewer@%s.service" % n in r.stdout
        assert "limn start %s" % n in r.stdout
    assert "(dry-run)" in r.stdout


def test_migrate_copies_configs_and_keeps_every_value(box):
    r = box["run"]("migrate")
    assert r.returncode == 0, r.stdout + r.stderr
    new = box["cfg"] / "limn"
    for n in ("paper-a", "paper-b", "paper-c"):
        old_vals = read_env(box["old_cfg"] / ("%s.env" % n))
        new_vals = read_env(new / ("%s.env" % n))
        for k, v in old_vals.items():
            assert new_vals[k] == v, (n, k)
        text = (new / ("%s.env" % n)).read_text()
        # old-name comments dropped
        assert not [ln for ln in text.splitlines() if ln.startswith("#") and "pin-viewer" in ln]
        assert text.startswith("# limn@%s" % n)
        assert not (new / ("%s.env" % n)).is_symlink()
    # A missing STATE_DIR is pinned to the old default so pins do not vanish.
    assert read_env(new / "paper-c.env")["STATE_DIR"] == str(box["old_root"] / "paper-c")
    # Old files stay.
    assert (box["old_cfg"] / "paper-a.env").is_symlink()
    assert (box["repo"] / "paper-a.env").read_text().startswith("# pin-viewer@paper-a")
    assert "symlink" in r.stdout
    # The leftover old app copies are reported, not touched.
    assert str(box["old_root"] / "app") in r.stdout and (box["old_root"] / "app").is_dir()


def test_a_value_with_a_line_separator_stays_on_one_line():
    """A config line ends at LF, as instances.sh reads it: a label pasted with U+2028 is read whole, and neither the copy
    nor the later STATE_DIR change writes it as two lines."""
    text = 'PORT=8001\nLABEL="a\u2028b"\nMANUSCRIPT=/x/y\nSTATE_DIR=/old\n'
    assert migrate.parse(text) == {"PORT": "8001", "LABEL": "a\u2028b", "MANUSCRIPT": "/x/y", "STATE_DIR": "/old"}
    assert migrate.set_state(text, "/new") == text.replace("/old", "/new")
    copied = migrate.render("paper", text, "/new", True)
    assert copied.split("\n")[2:] == text.replace("/old", "/new").split("\n")


def test_a_lone_carriage_return_does_not_split_a_line_of_the_copy(box):
    """A config line ends at LF, as instances.sh reads it: a CR inside a label stays in the label. Read as a line end it made two
    lines of one, and what followed it became a setting of its own."""
    old = box["old_cfg"] / "paper-c.env"
    old.write_bytes(old.read_bytes().replace(b"LABEL=paper-c", b"LABEL=paper\rMAIN=other.tex"))
    r = box["run"]("migrate", "paper-c")
    assert r.returncode == 0, r.stdout + r.stderr
    assert b"\nLABEL=paper\rMAIN=other.tex\n" in (box["cfg"] / "limn" / "paper-c.env").read_bytes()


def test_migrate_is_idempotent(box):
    assert box["run"]("migrate").returncode == 0
    before = box["snapshot"]()
    r = box["run"]("migrate")
    assert r.returncode == 0
    assert r.stdout.count("already migrated") == 3
    assert box["snapshot"]() == before


def test_conflicting_new_config_is_left_alone(box):
    new = box["cfg"] / "limn"
    new.mkdir(parents=True)
    (new / "paper-b.env").write_text("PORT=1\n")
    r = box["run"]("migrate", "paper-b")
    assert r.returncode == 1
    assert (new / "paper-b.env").read_text() == "PORT=1\n"
    assert "different values" in r.stdout


def test_unknown_name_fails(box):
    r = box["run"]("migrate", "nope")
    assert r.returncode == 1 and "nope" in r.stderr


def test_state_dirs_move_only_on_request_and_only_when_stopped(box):
    assert box["run"]("migrate").returncode == 0
    new_b = box["cfg"] / "limn" / "paper-b.env"
    target = box["data"] / "limn" / "paper-b"
    assert read_env(new_b)["STATE_DIR"] == str(box["old_root"] / "paper-b")
    # A running unit blocks the move.
    r = box["run"]("migrate", "--move-state", "paper-b", STUB_ACTIVE="pin-viewer@paper-b.service")
    assert r.returncode == 1 and "is running" in r.stdout
    assert not target.exists()
    # A busy local port blocks it too.
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        cfg = box["old_cfg"] / "paper-b.env"
        text = cfg.read_text()
        cfg.write_text(text.replace("PORT=%d\n" % box["fmt"]["port_b"], "PORT=%d\n" % s.getsockname()[1]))
        (box["cfg"] / "limn" / "paper-b.env").unlink()
        assert box["run"]("migrate", "paper-b").returncode == 0
        r = box["run"]("migrate", "--move-state", "paper-b")
        assert r.returncode == 1 and "in use" in r.stdout
        cfg.write_text(text)
    (box["cfg"] / "limn" / "paper-b.env").unlink()
    assert box["run"]("migrate", "paper-b").returncode == 0
    # Dry run shows the move but does nothing.
    r = box["run"]("migrate", "--move-state", "--dry-run", "paper-b")
    assert r.returncode == 0 and "(dry-run) state dir" in r.stdout and not target.exists()
    r = box["run"]("migrate", "--move-state", "paper-b")
    assert r.returncode == 0, r.stdout
    assert (target / "pins.jsonl").read_text() == '{"id": 2}\n'
    assert read_env(new_b)["STATE_DIR"] == str(target)
    # Running again is a no-op.
    r = box["run"]("migrate", "--move-state", "paper-b")
    assert r.returncode == 0 and "already migrated" in r.stdout


def test_a_move_that_was_stopped_halfway_is_finished_by_the_next_run(box):
    """Killed after the folder moved and before the config named its new place: a server would start there without pins."""
    assert box["run"]("migrate", "paper-b").returncode == 0
    config, target = box["cfg"] / "limn" / "paper-b.env", box["data"] / "limn" / "paper-b"
    (box["data"] / "limn").mkdir(exist_ok=True)
    (box["old_root"] / "paper-b").rename(target)
    reported = box["run"]("migrate", "paper-b")
    assert reported.returncode == 1 and "limn migrate --move-state paper-b" in reported.stdout
    assert "fine to keep using it" not in reported.stdout
    planned = box["run"]("migrate", "--move-state", "--dry-run", "paper-b")
    assert planned.returncode == 0 and read_env(config)["STATE_DIR"] == str(box["old_root"] / "paper-b")
    finished = box["run"]("migrate", "--move-state", "paper-b")
    assert finished.returncode == 0, finished.stdout
    assert read_env(config)["STATE_DIR"] == str(target)
    assert (target / "pins.jsonl").read_text() == '{"id": 2}\n'
    assert box["run"]("migrate", "--move-state", "paper-b").returncode == 0


@pytest.mark.parametrize("options", [(), ("--move-state",)])
def test_two_state_folders_are_left_for_the_user_to_compare(box, options):
    """A server that started after a move was cut off made an empty old folder, and the pins are in the new one only. No run may
    call the old one fine, move it, or name one of the two in the config: it cannot know which has the pins."""
    assert box["run"]("migrate", "paper-b").returncode == 0
    config, source, target = (
        box["cfg"] / "limn" / "paper-b.env",
        box["old_root"] / "paper-b",
        box["data"] / "limn" / "paper-b",
    )
    target.parent.mkdir(exist_ok=True)
    source.rename(target)
    source.mkdir()
    before = box["snapshot"]()
    r = box["run"]("migrate", *options, "paper-b")
    assert r.returncode == 1
    assert "fine to keep using it" not in r.stdout
    assert str(source) in r.stdout and str(target) in r.stdout and "compare" in r.stdout
    assert read_env(config)["STATE_DIR"] == str(source)
    assert box["snapshot"]() == before


def test_a_state_folder_under_both_names_needs_no_comparison(box):
    """The new data root is a link to the old one: there is one folder, and it is fine to keep using it."""
    (box["data"] / "limn").symlink_to(box["old_root"])
    r = box["run"]("migrate", "paper-b")
    assert r.returncode == 0 and "fine to keep using it" in r.stdout


@pytest.fixture
def two_file_systems(box, monkeypatch):
    """`limn migrate` in this process, with the old and the new data root as on two file systems: a rename between folders fails
    as the kernel fails it there."""
    rename = os.rename

    def across(source, target, **folders):
        """os.rename, refused unless both names are in one folder."""
        if Path(source).parent != Path(target).parent:
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(source), None, str(target))
        rename(source, target, **folders)

    monkeypatch.setattr(os, "rename", across)
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "PATH", "STUB_ACTIVE"):
        monkeypatch.setenv(key, box["env"][key])
    monkeypatch.delenv("LIMN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("LIMN_DATA_ROOT", raising=False)
    assert migrate.main(["paper-b"]) == 0
    return box


def test_a_state_folder_moves_to_another_file_system(two_file_systems):
    """The folder arrives whole, with its links as links, the config names it, and nothing is left of the old one or of the copy."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"
    (source / "build").mkdir()
    (source / "build" / "latest").symlink_to("r1")
    assert migrate.main(["--move-state", "paper-b"]) == 0
    assert (target / "pins.jsonl").read_text() == '{"id": 2}\n'
    assert os.readlink(target / "build" / "latest") == "r1"
    assert read_env(box["cfg"] / "limn" / "paper-b.env")["STATE_DIR"] == str(target)
    assert not source.exists() and [p.name for p in target.parent.iterdir()] == ["paper-b"]


def test_nothing_is_deleted_before_its_copy_is_on_the_disk(two_file_systems, monkeypatch):
    """The copy is all there is of the pins once the old folder goes, so a loss of power must not take it then."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"
    (source / "docs" / "ms").mkdir(parents=True)
    (source / "docs" / "ms" / "builds.json").write_text("{}")
    flushes, lost, real = Flushes(), [], shutil.rmtree

    def deleted(folder, *args, **options):
        """shutil.rmtree, after a look at what the disk has of the copy, its name and the config."""
        if Path(folder) == source:
            config = box["cfg"] / "limn" / "paper-b.env"
            lost.append(flushes.missing(target, config) + flushes.missing(target.parent)[:1])
        real(folder, *args, **options)

    monkeypatch.setattr(shutil, "rmtree", deleted)
    with flushes.watching():
        assert migrate.main(["--move-state", "paper-b"]) == 0
    assert lost == [[]]


def test_the_config_names_the_new_folder_only_once_its_name_lasts(box, monkeypatch):
    """A server that starts on a folder that is not there makes an empty one, with no pin in it."""
    for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "PATH", "STUB_ACTIVE"):
        monkeypatch.setenv(key, box["env"][key])
    monkeypatch.delenv("LIMN_CONFIG_DIR", raising=False)
    monkeypatch.delenv("LIMN_DATA_ROOT", raising=False)
    assert migrate.main(["paper-b"]) == 0
    target = box["data"] / "limn" / "paper-b"
    flushes, kept, real = Flushes(), [], migrate._write_config

    def written(file, text):
        """The write of the config, after a look at whether the folder it names would be there after a loss of power."""
        kept.append(flushes.seen.get(target.parent.stat().st_ino))
        real(file, text)

    monkeypatch.setattr(migrate, "_write_config", written)
    with flushes.watching():
        assert migrate.main(["--move-state", "paper-b"]) == 0
    assert kept[-1] == ["paper-b"]


def test_a_move_between_file_systems_killed_while_it_deletes_keeps_the_pins(two_file_systems, monkeypatch, capsys):
    """The old folder goes last. Killed in the middle of that, the config already names the whole new folder, and the next run says
    that something is left of the old one."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"

    def killed(folder, *_args, **_options):
        """shutil.rmtree, stopped after the pins."""
        (Path(folder) / "pins.jsonl").unlink()
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", killed)
        with pytest.raises(KeyboardInterrupt):
            migrate.main(["--move-state", "paper-b"])
    assert read_env(box["cfg"] / "limn" / "paper-b.env")["STATE_DIR"] == str(target)
    assert (target / "pins.jsonl").read_text() == '{"id": 2}\n'
    capsys.readouterr()
    assert migrate.main(["paper-b"]) == 0
    leftover = capsys.readouterr().out.partition("Other directories in the old data root")[2]
    assert str(source) in leftover


def test_a_move_between_file_systems_killed_while_it_copies_starts_over(two_file_systems, monkeypatch):
    """What a cut-off copy leaves is no state folder: the old one stays in use, and the next move copies all of it again."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"
    (source / "pages").mkdir()
    (source / "pages" / "1.png").write_bytes(b"png")

    def killed(original, copy, *_args, **_options):
        """shutil.copytree, stopped after a file of its own that the folder does not have."""
        Path(copy).mkdir(parents=True)
        (Path(copy) / "half").write_text("half")
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copytree", killed)
        with pytest.raises(KeyboardInterrupt):
            migrate.main(["--move-state", "paper-b"])
    assert not target.exists() and (source / "pins.jsonl").exists()
    assert migrate.main(["paper-b"]) == 0
    assert migrate.main(["--move-state", "paper-b"]) == 0
    assert sorted(p.name for p in target.iterdir()) == ["pages", "pins.jsonl"]
    assert [p.name for p in target.parent.iterdir()] == ["paper-b"]


def test_a_state_folder_that_cannot_be_copied_stays_in_use(two_file_systems, monkeypatch, capsys):
    """A full disk: the reason is said, the config still names the old folder, and no half copy is left."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"

    def full(original, copy, *_args, **_options):
        """shutil.copytree on a disk without room."""
        Path(copy).mkdir(parents=True)
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(copy))

    monkeypatch.setattr(shutil, "copytree", full)
    capsys.readouterr()
    assert migrate.main(["--move-state", "paper-b"]) == 1
    said = capsys.readouterr().out
    assert "not moved: " in said and os.strerror(errno.ENOSPC) in said and " -> " not in said
    assert read_env(box["cfg"] / "limn" / "paper-b.env")["STATE_DIR"] == str(source)
    assert (source / "pins.jsonl").exists() and list(target.parent.iterdir()) == []


def test_an_old_state_folder_that_cannot_be_deleted_is_named(two_file_systems, monkeypatch, capsys):
    """A build container left files of another account in it. The move has worked, so it says what is left and where."""
    box = two_file_systems
    source, target = box["old_root"] / "paper-b", box["data"] / "limn" / "paper-b"

    def refused(folder, *_args, **_options):
        """shutil.rmtree on a file this account may not delete."""
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(folder))

    monkeypatch.setattr(shutil, "rmtree", refused)
    capsys.readouterr()
    assert migrate.main(["--move-state", "paper-b"]) == 0
    said = capsys.readouterr().out
    assert " -> " in said and "could not delete" in said and str(source) in said
    assert read_env(box["cfg"] / "limn" / "paper-b.env")["STATE_DIR"] == str(target)


def test_a_config_link_into_a_missing_folder_is_replaced(box):
    """The repository the link leads to is gone, so there is nothing to write to: the config takes the link's place."""
    config = box["cfg"] / "limn" / "paper-b.env"
    config.parent.mkdir(parents=True)
    config.symlink_to(box["tmp"] / "gone" / "paper-b.env")
    r = box["run"]("migrate", "paper-b")
    assert r.returncode == 0, r.stderr
    assert not config.is_symlink() and read_env(config)["LABEL"] == "Long-DemoPaper1"


def test_state_outside_the_old_root_is_never_moved(box):
    r = box["run"]("migrate", "--move-state", "paper-a")
    assert r.returncode == 0
    assert (box["legacy_state"] / "pins.jsonl").exists()
    assert read_env(box["cfg"] / "limn" / "paper-a.env")["STATE_DIR"] == str(box["legacy_state"])
    assert "kept as is" in r.stdout


def test_limn_run_uses_the_migrated_config(box):
    assert box["run"]("migrate").returncode == 0
    r = box["run"]("run", "paper-a", LIMN_PRINT_ARGV="1")
    assert r.returncode == 0, r.stderr
    argv = r.stdout.splitlines()
    assert argv[argv.index("--port") + 1] == str(box["fmt"]["port_a"])
    assert argv[argv.index("--state-dir") + 1] == str(box["legacy_state"])
    assert "ms=본문:main.tex" in argv and "--git-pull" in argv and "--no-build" in argv
