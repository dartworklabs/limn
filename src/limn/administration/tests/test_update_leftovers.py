"""An installation that was cut off is cleared before the next one, which uv refuses otherwise."""

import sys

import pytest

from limn.administration import update_transaction_service as swap
from limn.administration.update_leftovers_service import drop_leftovers, main


@pytest.fixture
def uv(tmp_path):
    """A stand-in for uv whose tool folder is tmp_path/tools. Like uv 0.8, it does not install over metadata of Limn that has no
    RECORD, and has taken the limn command away by then."""
    program = tmp_path / "uv"
    program.write_text(
        """#!/bin/sh
root=${0%/*}
[ "$1 $2" = "tool dir" ] && { echo "$root/tools"; exit 0; }
rm -f "$root/limn"
for folder in "$root"/tools/dartwork-limn/lib/python3*/site-packages/dartwork_limn-*.dist-info; do
    [ -e "$folder/RECORD" ] || { echo "error: failed to open file $folder/RECORD" >&2; exit 2; }
done
printf '#!/bin/sh\\necho limn 0.4.80\\n' > "$root/limn"
chmod 700 "$root/limn"
"""
    )
    program.chmod(0o700)
    return program


@pytest.fixture
def site(tmp_path):
    """The packages of the installed tool: Limn 0.4.80, whole, and another package without a RECORD."""
    folder = tmp_path / "tools" / "dartwork-limn" / "lib" / "python3.12" / "site-packages"
    (folder / "dartwork_limn-0.4.80.dist-info").mkdir(parents=True)
    (folder / "dartwork_limn-0.4.80.dist-info" / "RECORD").write_text("limn/__init__.py,,\n")
    (folder / "other-1.0.dist-info").mkdir()
    return folder


def names(folder):
    """What is in a folder, by name."""
    return sorted(path.name for path in folder.iterdir())


def test_the_offline_install_goes_through_after_one_that_was_cut_off(uv, site, tmp_path):
    """The recovery of an automatic update runs after exactly such a cut, and it stops for good when it fails once."""
    cut = site / "dartwork_limn-0.4.79.dist-info"
    cut.mkdir()
    (cut / "METADATA").write_text("Name: dartwork-limn\n")
    swap.install(swap.Tools(uv, tmp_path / "limn", tmp_path / "python"), tmp_path / "a.whl", "0.4.80")
    assert names(site) == ["dartwork_limn-0.4.80.dist-info", "other-1.0.dist-info"]


def test_only_metadata_of_limn_without_its_list_of_files_is_taken(uv, site, capsys):
    """A whole installation, another package and a folder that is a link elsewhere stay, and then nothing is said."""
    elsewhere = site.parent / "elsewhere"
    elsewhere.mkdir()
    (site / "dartwork_limn-0.1.0.dist-info").symlink_to(elsewhere)
    before = names(site)
    assert main([str(uv)]) == 0
    assert (names(site), capsys.readouterr().err) == (before, "")
    (site / "dartwork_limn-0.4.79.dist-info").mkdir()
    assert main([str(uv)]) == 0
    assert names(site) == before
    assert "an earlier update was cut off" in capsys.readouterr().err


@pytest.mark.parametrize("said", ["exit 1", "exit 0", "echo /nonexistent"])
def test_an_uv_without_a_tool_folder_leaves_the_rest_to_the_installation(tmp_path, said):
    """Nothing is raised: the installation that follows tells what is wrong with uv."""
    program = tmp_path / "uv"
    program.write_text("#!/bin/sh\n%s\n" % said)
    program.chmod(0o700)
    assert drop_leftovers(program) == []
    assert drop_leftovers(tmp_path / "none") == []
    assert drop_leftovers(sys.executable) == []
