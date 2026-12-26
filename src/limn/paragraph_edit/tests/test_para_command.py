"""`limn para` as an agent runs it: what it prints, what it exits with, and what is on disk afterwards.

Run: uv run pytest -q src/limn/paragraph_edit/tests/test_para_command.py
"""

import os
import struct
import subprocess
import sys
import threading
import time

import pytest

from limn import cli
from limn.paragraph_edit import edit_service
from limn.platform.paragraphs import read_paragraphs

from helpers_crash import Disk
from helpers_office import docx, hwp


@pytest.fixture
def document(tmp_path, monkeypatch):
    """A .hwp file of three paragraphs, with a cache folder of the test's own."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    file = tmp_path / "글" / "보고서.hwp"
    file.parent.mkdir()
    file.write_bytes(hwp(["하나", "둘", "셋"]))
    file.chmod(0o640)
    return file


@pytest.fixture
def para(capsys):
    """Run `limn para` with these words: (exit status, standard output, standard error)."""

    def run(*words):
        """One run."""
        try:
            status = cli.main(["para", *map(str, words)])
        except SystemExit as ended:
            status = ended.code
        said = capsys.readouterr()
        return status, said.out, said.err

    return run


def texts(file):
    """The paragraphs of the file now."""
    return [paragraph.text for paragraph in read_paragraphs(file, file.read_bytes())]


def copies(tmp_path):
    """The copies kept, oldest first."""
    return sorted(p for p in (tmp_path / "cache").rglob("*") if p.is_file() and p.name != "lock")


def test_show_prints_the_paragraphs_asked_for_with_their_numbers(document, para):
    """The numbers are those of a pin."""
    assert para("show", document) == (0, "1\t하나\n2\t둘\n3\t셋\n", "")
    assert para("show", document, "2") == (0, "2\t둘\n", "")
    assert para("show", document, "2-3") == (0, "2\t둘\n3\t셋\n", "")


@pytest.mark.parametrize(("wanted", "status"), [("4", 1), ("2-4", 1), ("0", 2), ("3-2", 2), ("x", 2), ("1-", 2)])
def test_show_refuses_a_range_that_is_none(document, para, wanted, status):
    """Half an answer would look like the whole one."""
    done = para("show", document, wanted)
    assert done[0] == status and done[1] == "" and done[2]


def test_set_changes_the_file_and_keeps_it_as_it_was(document, para, tmp_path):
    """The path of the copy is printed, the file keeps its permissions, and nothing is left beside it."""
    before = document.read_bytes()
    status, said, _ = para("set", document, 2, "--was", "둘", "--text", "두 번째")
    assert (status, texts(document)) == (0, ["하나", "두 번째", "셋"])
    (copy,) = copies(tmp_path)
    assert said == "paragraph 2 changed\nthe file as it was: %s\n" % copy
    assert copy.read_bytes() == before
    assert document.stat().st_mode & 0o777 == 0o640 and copy.stat().st_mode & 0o777 == 0o600
    assert os.listdir(document.parent) == [document.name]


def test_insert_and_delete_say_which_number_and_what_moved(document, para):
    """An agent with more pins on the document has to count again."""
    status, said, _ = para("insert", document, "--after", 1, "--text", "새 글")
    assert (status, texts(document)) == (0, ["하나", "새 글", "둘", "셋"])
    assert said.startswith("paragraph 2 added; the ones behind it count one more now\n")
    status, said, _ = para("delete", document, 3, "--was", "둘")
    assert (status, texts(document)) == (0, ["하나", "새 글", "셋"])
    assert said.startswith("paragraph 3 deleted; the ones behind it count one less now\n")


def test_a_refusal_shows_the_text_now_and_changes_nothing(document, para, tmp_path):
    """The caller sees at once what somebody else wrote."""
    before = document.read_bytes()
    status, said, why = para("set", document, 2, "--was", "옛 글", "--text", "새 글")
    assert (status, said) == (1, "") and why.endswith("reads otherwise now:\n둘\n")
    assert para("delete", document, 9, "--was", "")[0] == 1
    assert para("set", document, 2, "--was", "둘", "--text", "두\n줄")[0] == 2
    assert document.read_bytes() == before and copies(tmp_path) == []


@pytest.mark.parametrize("mark", ["~$보고서.hwp", "~$고서.hwp", "~$서.hwp", ".~lock.보고서.hwp#"])
def test_a_document_open_in_a_word_processor_is_left_alone(document, para, mark):
    """Saving there would undo the change without a word."""
    (document.parent / mark).write_text("")
    status, _, why = para("set", document, 2, "--was", "둘", "--text", "x")
    assert status == 1 and mark in why and texts(document)[1] == "둘"


def test_a_file_changed_while_the_command_works_is_left_as_it_was_written(document, para, monkeypatch, tmp_path):
    """The last look is right before the file is replaced."""
    real = edit_service.edited

    def slow(name, raw, edit):
        """Somebody saves the document while the change is made."""
        made = real(name, raw, edit)
        document.write_bytes(hwp(["다른 사람의 글", "둘"]))
        return made

    monkeypatch.setattr(edit_service, "edited", slow)
    status, _, why = para("set", document, 2, "--was", "둘", "--text", "x")
    assert status == 1 and "meanwhile" in why
    assert texts(document) == ["다른 사람의 글", "둘"]
    assert os.listdir(document.parent) == [document.name]


def test_two_commands_at_once_both_take_effect(document, monkeypatch):
    """The second one waits for the first and starts from what it wrote."""
    real = edit_service.edited

    def slow(name, raw, edit):
        """A change that takes long enough for the other to come in between."""
        time.sleep(0.3)
        return real(name, raw, edit)

    monkeypatch.setattr(edit_service, "edited", slow)
    calls = [["1", "--was", "하나", "--text", "일"], ["3", "--was", "셋", "--text", "삼"]]
    threads = [threading.Thread(target=cli.main, args=(["para", "set", str(document), *call],)) for call in calls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert texts(document) == ["일", "둘", "삼"]


def test_a_loss_of_power_leaves_the_document_as_it_was_or_changed_with_its_copy_kept(document, para, tmp_path):
    """There is no moment without the words that were there before, and after the answer the change is made."""
    before = document.read_bytes()
    (tmp_path / "cache").mkdir()
    disk = Disk(tmp_path)
    with disk.watching():
        assert para("set", document, 2, "--was", "둘", "--text", "새 둘")[0] == 0
    name, after = str(document.relative_to(tmp_path)), document.read_bytes()
    for told, tree in disk.states():
        assert tree[name] in ((after,) if told else (before, after))
        assert tree[name] == before or before in [raw for file, raw in tree.items() if file != name]


def test_what_a_killed_change_left_beside_the_document_goes_with_the_next_one(document, para):
    """A person sees the folder of the document. A file that another document's change is writing stays."""
    mark = ".limn-%s-" % edit_service.copies_folder(document.resolve()).name
    left, other = document.with_name(mark + "abc.hwp"), document.with_name(".limn-0123456789abcdef-abc.hwp")
    for file in (left, other):
        file.write_bytes(b"half")
    assert para("set", document, 2, "--was", "둘", "--text", "새 둘")[0] == 0
    assert (left.exists(), other.exists()) == (False, True)


def test_only_the_last_copies_of_a_document_are_kept(document, para, tmp_path, monkeypatch):
    """The cache does not grow for ever, and another document's copies are not counted."""
    monkeypatch.setattr(edit_service, "KEPT", 3)
    other = document.with_name("다른.docx")
    other.write_bytes(docx("글"))
    assert para("set", other, 1, "--was", "글", "--text", "새 글")[0] == 0
    for number in range(5):
        now = texts(document)[0]
        assert para("set", document, 1, "--was", now, "--text", "글 %d" % number)[0] == 0
    kept = [copy for copy in copies(tmp_path) if copy.name.endswith(document.name)]
    assert [texts(copy)[0] for copy in kept] == ["글 1", "글 2", "글 3"]
    assert len(copies(tmp_path)) == 4


def test_a_link_to_the_document_stays_a_link(document, para, tmp_path):
    """The file behind it is changed."""
    link = tmp_path / "링크.hwp"
    link.symlink_to(document)
    assert para("set", link, 1, "--was", "하나", "--text", "일")[0] == 0
    assert link.is_symlink() and texts(document)[0] == "일"


def test_the_other_name_of_a_changed_file_is_warned_about_once(document, para, tmp_path):
    """A new file takes the place of the old one, so a hard link keeps the old text. The change is made all the same,
    and one line says which name was left behind."""
    beside, elsewhere = document.with_name("같은 글.hwp"), tmp_path / "먼 글.hwp"
    os.link(document, beside)
    status, said, why = para("set", document, 1, "--was", "하나", "--text", "일")
    assert status == 0 and said.startswith("paragraph 1 changed\n")
    assert why.count("\n") == 1 and why.startswith("limn para: ") and str(beside) in why and "old text" in why
    assert texts(document)[0] == "일" and texts(beside)[0] == "하나"
    assert para("set", document, 1, "--was", "일", "--text", "하나")[2] == ""
    os.link(document, elsewhere)
    why = para("set", document, 1, "--was", "하나", "--text", "일")[2]
    assert why.count("\n") == 1 and "1 other name" in why and "old text" in why
    assert para("set", document, 1, "--was", "일", "--text", "하나")[2] == ""


@pytest.mark.skipif(os.geteuid() == 0, reason="root may write to any file")
def test_a_read_only_document_is_left_alone(document, para, tmp_path):
    """Replacing the file would pass over the protection, which the folder's permissions allow."""
    document.chmod(0o440)
    status, _, why = para("set", document, 2, "--was", "둘", "--text", "x")
    assert status == 1 and "read-only" in why
    assert texts(document)[1] == "둘" and copies(tmp_path) == []


def test_people_who_share_the_document_can_still_open_it(document, para):
    """A new file takes the place of the old one. It belongs to the same group and lets in the same people; its time is
    that of the change."""
    others = [group for group in os.getgroups() if group != document.stat().st_gid]
    # the owner, user 1 as well, the group, the most that both may do, everyone else
    people = ((1, 6, 0xFFFFFFFF), (2, 6, 1), (4, 4, 0xFFFFFFFF), (16, 6, 0xFFFFFFFF), (32, 0, 0xFFFFFFFF))
    access = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *one) for one in people)
    if others:
        os.chown(document, -1, others[0])
    try:
        os.setxattr(document, "system.posix_acl_access", access)
    except (AttributeError, OSError):
        access = b""
    if not (others or access):
        pytest.skip("this account has one group and the disk keeps no access lists")
    os.utime(document, (1, 1))
    was = document.stat()
    assert para("set", document, 2, "--was", "둘", "--text", "x")[0] == 0
    now = document.stat()
    assert (now.st_gid, now.st_mode) == (was.st_gid, was.st_mode) and now.st_ino != was.st_ino
    assert now.st_mtime > 1
    if access:
        assert os.getxattr(document, "system.posix_acl_access") == access


def test_a_copy_the_disk_has_no_room_for_does_not_stay(document, para, tmp_path):
    """Half a document under the name of a copy would be taken for the file as it was."""
    script = (
        "import resource, signal, sys\n"
        "from limn import cli\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (1000, 1000))\n"
        "sys.exit(cli.main(sys.argv[1:]))\n"
    )
    before = document.read_bytes()
    words = ["para", "set", str(document), "2", "--was", "둘", "--text", "x"]
    ended = subprocess.run(
        [sys.executable, "-c", script, *words], capture_output=True, text=True, timeout=60, check=False
    )
    assert ended.returncode == 1 and ended.stderr.startswith("limn para: "), ended.stderr
    assert document.read_bytes() == before and copies(tmp_path) == []
    assert [file.name for file in document.parent.iterdir()] == [document.name]


def test_a_document_with_the_longest_name_is_kept_too(document, para, tmp_path):
    """The copy's name has a time in front, and a file name holds 255 bytes."""
    long = document.with_name("a" + "가" * 83 + ".hwp")
    document.rename(long)
    assert para("set", long, 2, "--was", "둘", "--text", "x")[0] == 0
    (copy,) = copies(tmp_path)
    assert copy.name.endswith("가.hwp") and texts(copy)[1] == "둘"


@pytest.mark.parametrize("name", ["없는.hwp", "글.txt", "손상.docx"])
def test_a_file_that_is_no_readable_document_is_one_line_and_status_one(tmp_path, para, name):
    """Never a traceback."""
    if name != "없는.hwp":
        (tmp_path / name).write_bytes(b"not a document")
    for words in (("show", tmp_path / name), ("delete", tmp_path / name, 1, "--was", "")):
        status, said, why = para(*words)
        assert (status, said) == (1, "") and why.startswith("limn para: ") and why.count("\n") == 1
        assert "Errno" not in why


@pytest.mark.parametrize("lock", ["~$서.hwp", "~$port.docx", ".~lock.보고서.hwp#"])
def test_a_lock_file_is_said_to_be_one(document, para, lock):
    """It is not a damaged document, nor one of another type: the person took the wrong one of two names."""
    file = document.with_name(lock)
    file.write_bytes(b"alice")
    for words in (("show", file), ("set", file, 1, "--was", "x", "--text", "y")):
        status, said, why = para(*words)
        assert (status, said) == (1, "") and "%s is not the document" % file in why and why.count("\n") == 1
    assert file.read_bytes() == b"alice"


def test_setup_passes_on_what_kept_the_image_from_being_made(para, monkeypatch):
    """Without Docker it says so and fails."""
    monkeypatch.setenv("PATH", "")
    status, _, why = para("setup")
    assert status == 1 and "Docker does not answer" in why


def test_show_needs_no_more_than_the_package(document):
    """The command loads neither the server nor the build code, and runs from a fresh interpreter."""
    code = (
        "import sys; from limn.paragraph_edit import cmd_para; status = cmd_para(['show', sys.argv[1], '1'], lambda: None);"
        "print(status, 'limn.server' in sys.modules, any(m.startswith('limn.builds') for m in sys.modules))"
    )
    done = subprocess.run([sys.executable, "-c", code, document], capture_output=True, text=True, check=True)
    assert done.stdout == "1\t하나\n0 False False\n"


def test_show_ends_quietly_when_its_reader_has_read_enough(tmp_path):
    """`limn para show … | head -1` prints the line and no complaint about the closed pipe."""
    file = tmp_path / "long.docx"
    file.write_bytes(docx(*("문단 %d " % n + "글" * 90 for n in range(3000))))
    code = (
        "import sys; from limn.paragraph_edit import cmd_para; sys.exit(cmd_para(['show', sys.argv[1]], lambda: None))"
    )
    with subprocess.Popen([sys.executable, "-c", code, file], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as show:
        assert show.stdout.readline().decode().startswith("1\t문단 0")
        show.stdout.close()
        assert (show.stderr.read(), show.wait()) == (b"", 0)
