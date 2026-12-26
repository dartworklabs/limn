"""limn.builds.tex_sessions_service with tex_image/serve.pl, and limn.platform.tool_route - tools asked many times
through sessions that stay open.

A session here is serve.pl started directly, without Docker: what lies between the two is the pipe of `docker exec -i`.
test_tex_container.py runs the same route into a real container.

Run: uv run pytest -q src/limn/builds/tests/test_tex_sessions.py
"""

import random
import shutil
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

import pytest

from limn.builds import tex_sessions_service
from limn.builds.tex_container_service import IMAGE_DIR
from limn.builds.tex_sessions_service import IDLE_MAX, SessionLost, Sessions, unpacked
from limn.platform import tool_route

from helpers_process import process_gone

pytestmark = pytest.mark.skipif(shutil.which("perl") is None, reason="perl not available")
ECHO = "import sys; sys.stdout.write('\\0'.join(sys.argv[1:])); sys.stderr.write('warned'); sys.exit(3)"


def python(code, *args):
    """The command that runs code with args."""
    return [sys.executable, "-c", code, *args]


@pytest.fixture
def opened(tmp_path):
    """Sessions of serve.pl, and the file that gets one line for each session opened."""
    log = tmp_path / "opened"
    log.touch()
    sessions = Sessions(["sh", "-c", 'echo $$ >>"$0"; exec perl "$1"', str(log), str(IMAGE_DIR / "serve.pl")])
    yield sessions, log
    sessions.close()


def test_a_route_answers_as_a_tool_started_here_does(opened):
    """Whoever asks cannot tell the route from PATH: arguments, both outputs, status, and text decoding."""
    sessions, _log = opened
    asked = python(ECHO, "", "a b", "줄\nbreak", "$HOME'\"", "12 34\n", "", "")
    here, here_text = tool_route.run_tool(asked, 20), tool_route.run_text_tool(asked, 20)
    tool_route.set_route([sys.executable], sessions.run)
    try:
        there, there_text = tool_route.run_tool(asked, 20), tool_route.run_text_tool(asked, 20)
    finally:
        tool_route.drop_route(sessions.run)
    assert here.returncode == 3
    assert (there.returncode, there.stdout, there.stderr) == (here.returncode, here.stdout, here.stderr)
    assert (there_text.stdout, there_text.stderr) == (here_text.stdout, here_text.stderr)


def test_calls_one_after_another_share_a_session(opened):
    """The point of a session: the second call costs no new client. A page image's size comes through whole."""
    sessions, log = opened
    code = "import sys; sys.stdout.buffer.write(bytes(range(256)) * int(sys.argv[1]))"
    for times in (1, 20000, 0, 3):
        assert sessions.run(python(code, str(times)), 20).stdout == bytes(range(256)) * times
    assert len(log.read_text().split()) == 1


@pytest.mark.parametrize("module", [True, False])
def test_a_page_picture_crosses_docker_packed_and_arrives_whole(tmp_path, module):
    """Docker's pipe is slower than drawing a page, whose picture is mostly white. Sizes around the one from which
    outputs are packed, white and noise, come through unchanged, also with a Perl that has no zlib (--tex-image)."""
    lacks = tmp_path / "Compress" / "Raw"
    lacks.mkdir(parents=True)
    if not module:
        (lacks / "Zlib.pm").write_text("die 'not here';\n")
    crossed = tmp_path / "crossed"
    serve = 'perl -I "$1" "$2" | tee "$0"'
    sessions = Sessions(["sh", "-c", serve, str(crossed), str(tmp_path), str(IMAGE_DIR / "serve.pl")])
    noise = random.Random(1)
    file = tmp_path / "output"
    code = "import pathlib, sys; sys.stdout.buffer.write(pathlib.Path(sys.argv[1]).read_bytes()); print('w', file=sys.stderr)"
    try:
        for size in (0, 1, 65535, 65536, 65537, 1_000_003):
            for output in (b"\xff" * size, noise.randbytes(size)):
                file.write_bytes(output)
                done = sessions.run(python(code, str(file)), 20)
                assert (done.stdout == output, done.stderr) == (True, b"w\n")
        before = crossed.stat().st_size
        file.write_bytes(b"\xff" * 6_000_000)
        assert len(sessions.run(python(code, str(file)), 20).stdout) == 6_000_000
        assert (crossed.stat().st_size - before < 100_000) is module
    finally:
        sessions.close()


@pytest.mark.parametrize(
    ("sent", "size"),
    [
        (zlib.compress(b"x" * 100), 99),
        (zlib.compress(b"x" * 100), 101),
        (zlib.compress(b"x" * 1_000_000), 0),
        (zlib.compress(b"x" * 100)[:-8], 100_000),
        (zlib.compress(b"x" * 100)[:-4], 100),
        (zlib.compress(b"x" * 100)[:-1] + b"?", 100),
        (zlib.compress(b"x" * 100) + b"more", 100),
        (zlib.compress(b"x" * 100)[:2], 0),
        (b"no stream", 9),
    ],
)
def test_an_answer_that_does_not_unpack_to_its_size_is_no_answer(sent, size):
    """The container draws files Limn does not trust: what it sends never grows past what it announced, and a stream
    that broke off before its checksum, or goes on after it, is not taken for a whole one."""
    with pytest.raises(SessionLost):
        unpacked(sent, size)


def test_a_whole_stream_unpacks_whatever_its_size():
    """The end of a stream is told apart from a cut whether or not the output filled what was asked for: every size
    around zlib's own steps, white and noise, comes back, and the same stream without its last byte does not."""
    noise = random.Random(2)
    for size in [*range(300), *(step + off for step in (1 << 14, 1 << 15, 1 << 16) for off in (-1, 0, 1))]:
        for text in (b"\xff" * size, noise.randbytes(size)):
            sent = zlib.compress(text, level=1)
            assert unpacked(sent, size) == text
            with pytest.raises(SessionLost):
                unpacked(sent[:-1], size)


@pytest.fixture
def scripted(tmp_path):
    """Makes Sessions of a program that answers its calls with the byte strings given, in turn, whatever is asked, and
    then waits for its input to end; and the file that gets one line for each session opened."""
    log = tmp_path / "scripted"
    log.touch()
    made: list[Sessions] = []
    code = (
        "import sys\nopen(sys.argv[1], 'a').write('opened\\n')\nask, say = sys.stdin.buffer, sys.stdout.buffer\n"
        "for answer in sys.argv[2:]:\n"
        "    ask.read(int(ask.readline().split()[1]))\n    say.write(bytes.fromhex(answer))\n    say.flush()\n"
        "ask.read()\n"
    )

    def answering(*answers: bytes) -> tuple[Sessions, Path]:
        """The sessions, each of which gives these answers, and the log."""
        made.append(Sessions(python(code, str(log), *(answer.hex() for answer in answers))))
        return made[-1], log

    yield answering
    for sessions in made:
        sessions.close()


GOOD = b"0 0 2 0 0\nOK"
BOMB = zlib.compress(b"\0" * 1_048_577)


def assert_lost(sessions: Sessions) -> None:
    """A call is given up as one that no session answers, rather than waited for until its time runs out."""
    with pytest.raises(FileNotFoundError):
        sessions.run(["tool"], 5)


@pytest.mark.parametrize(
    "answer",
    [
        b"0 0 -1 0 0\n" + GOOD,
        b"0 0 2 -1 0\nOK" + GOOD,
        b"0 0 2 0 -5\nOK" + GOOD,
        b"-1 0 2 0 0\nOK",
        b"0 2 2 0 0\nOK",
        b"0 0 +2 0 0\nOK",
        b"0 0 0_2 0 0\nOK",
        b"0 0 2 0\nOK",
        b"0 0 2 0 0 0\nOK",
        b"\n",
        b"0 0 2 0 " + b"0" * 5000 + b"\nOK",
        GOOD + b"more",
    ],
)
def test_a_session_that_answers_out_of_form_is_not_used_again(scripted, answer):
    """What the container says is read whole or not at all: a count that is no count would hand on a part of the output
    and leave the rest for the next call to take for its own answer."""
    sessions, log = scripted(answer, GOOD)
    for opened_so_far in (1, 2):
        assert_lost(sessions)
        assert len(log.read_text().split()) == opened_so_far


def test_calls_at_the_same_time_do_not_wait_for_each_other(opened, tmp_path):
    """Each of two calls ends only once the other has started."""
    sessions, log = opened
    code = (
        "import pathlib, sys, time\nmine, other = map(pathlib.Path, sys.argv[1:])\nmine.touch()\n"
        "while not other.exists(): time.sleep(0.01)\n"
    )
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    done = []
    calls = [
        threading.Thread(target=lambda pair=pair: done.append(sessions.run(python(code, *pair), 20).returncode))
        for pair in ((a, b), (b, a))
    ]
    for call in calls:
        call.start()
    for call in calls:
        call.join(30)
    assert done == [0, 0]
    assert len(log.read_text().split()) == 2


def test_a_tool_out_of_time_is_killed_and_the_session_goes_on(opened, tmp_path):
    """The tool's children end too, and the next call gets its own answer, not what is left of the last one."""
    sessions, log = opened
    code = (
        "import subprocess, sys, time\nprint('late', flush=True)\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "open(sys.argv[1], 'w').write(str(child.pid))\ntime.sleep(60)\n"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        sessions.run(python(code, str(tmp_path / "pid")), 3)
    child = int((tmp_path / "pid").read_text())
    deadline = time.monotonic() + 10
    while not process_gone(child) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert process_gone(child)
    assert sessions.run(python("print('mine')"), 20).stdout == b"mine\n"
    assert len(log.read_text().split()) == 1


def test_a_session_that_ended_while_idle_is_replaced(opened):
    """An idle client may be killed or lose its container's daemon: the next call opens another and is answered."""
    sessions, log = opened
    sessions.run(python(""), 20)
    first = int(log.read_text())
    subprocess.run(["kill", "-9", str(first)], check=True)
    assert sessions.run(python("print('again')"), 20).stdout == b"again\n"
    assert len(log.read_text().split()) == 2


@pytest.mark.parametrize(
    "answer",
    [
        b"0 0 1048577 0 0\n",
        b"0 0 0 1048577 0\n",
        b"0 0 600000 600000 0\n",
        b"0 0 10 0 1048577\n",
        b"0 0 1048577 0 %d\n%s" % (len(BOMB), BOMB),
    ],
    ids=["output", "warnings", "both", "packed", "unpacked"],
)
def test_an_answer_past_what_a_tool_can_say_is_not_waited_for(scripted, monkeypatch, answer):
    """The container draws files Limn does not trust: it cannot make the server hold as much as it likes, sent as it is
    or packed. The tool failed then, and is not told to be missing; the session that would go on saying it is ended."""
    monkeypatch.setattr(tex_sessions_service, "ANSWER_MAX", 1 << 20)
    sessions, log = scripted(answer, GOOD)
    done = sessions.run(["tool"], 5)
    assert (done.returncode, done.stdout) == (1, b"")
    assert done.stderr == b"its output is over 1 MB"
    sessions.run(["tool"], 5)
    assert len(log.read_text().split()) == 2


def test_a_first_line_that_never_ends_is_not_waited_for(scripted):
    """Nor can it make the server hold a head that goes on and on."""
    sessions, _log = scripted(b"0" * 200)
    assert_lost(sessions)


def test_a_poster_drawn_finely_is_an_answer():
    """The largest thing asked for in earnest, an A0 page at 300 dpi, stays under what an answer may hold."""
    assert tex_sessions_service.ANSWER_MAX > 3 * 9934 * 14044


def test_what_a_session_said_unasked_is_no_answer(tmp_path):
    """Bytes that arrive while a session is idle would shift every later answer: the next call opens another."""
    said, log = tmp_path / "said", tmp_path / "log"
    code = (
        "import pathlib, sys\nsaid, log = map(pathlib.Path, sys.argv[1:])\nfirst = not log.exists()\n"
        "ask, say = sys.stdin.buffer, sys.stdout.buffer\nopen(log, 'a').write('opened\\n')\n"
        "while head := ask.readline():\n"
        "    ask.read(int(head.split()[1]))\n    say.write(b'0 0 2 0 0\\nOK')\n    say.flush()\n"
        "    if first:\n        import time\n        time.sleep(0.2)\n"
        "        say.write(b'0 0 3 0 0\\nBAD')\n        say.flush()\n        said.touch()\n"
    )
    sessions = Sessions(python(code, str(said), str(log)))
    try:
        assert sessions.run(["tool"], 20).stdout == b"OK"
        while not said.exists():
            time.sleep(0.01)
        assert sessions.run(["tool"], 20).stdout == b"OK"
        assert log.read_text().split() == ["opened", "opened"]
    finally:
        sessions.close()


def test_a_tool_that_cannot_be_reached_is_a_missing_tool(opened, tmp_path):
    """Callers answer FileNotFoundError with "not found": no such tool, a container that is gone, no docker."""
    sessions, _log = opened
    for route in (sessions, Sessions(["false"]), Sessions([str(tmp_path / "no-docker")])):
        with pytest.raises(FileNotFoundError):
            route.run(["no-such-tool"], 5)


def test_no_session_stays_open_after_close(opened):
    """close() ends the idle ones, and a call that was still running ends its own."""
    sessions, log = opened
    late = threading.Thread(target=lambda: sessions.run(python("import time; time.sleep(1)"), 20))
    late.start()
    while not log.read_text():
        time.sleep(0.01)
    sessions.run(python(""), 20)
    sessions.close()
    late.join(30)
    assert len(log.read_text().split()) == 2 <= IDLE_MAX
    with pytest.raises(FileNotFoundError):
        sessions.run(python(""), 20)
    assert len(log.read_text().split()) == 2, "a call that comes after opens none"
    assert all(process_gone(int(pid)) for pid in log.read_text().split())
