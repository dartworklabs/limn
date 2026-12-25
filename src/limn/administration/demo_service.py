"""`limn demo`: a sample document with three pins on this computer, gone when the command ends.

It is `limn serve` with the arguments a person would type: `--auth local`, the loopback address, a source folder and a
state folder. The pins are made through the running server's HTTP API, by the local owner and by an agent token, so
they are ordinary pins and this module knows nothing about how pins are stored.
"""

import argparse
import http.client
import os
import shlex
import signal
import sys
import tempfile
import threading
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path

from limn.administration.api_answer_parse import created_pin
from limn.administration.api_client_service import call
from limn.platform.text import split_lines

SAMPLE = Path(__file__).resolve().parent / "demo" / "notes.md"
AGENT = "demo-agent"
REQUEST_TIMEOUT = 10.0  # seconds one request of the demo may take

# (command-line arguments of `limn serve`, called with the port once the server listens) -> serves until it is stopped.
Serve = Callable[[Sequence[str], Callable[[int], None]], None]
# (state folder, token name) -> an agent token of that server, valid inside the `with` block.
AgentToken = Callable[[Path, str], AbstractContextManager[str]]


@dataclass(frozen=True)
class SamplePin:
    """One pin of the sample: the line it points at, its note, and for a pin the agent handles the text that was on
    that line before, with the agent's reply. `confirmed` says the owner has accepted the result."""

    line: int
    note: str
    before: str | None = None
    reply: str = ""
    confirmed: bool = False


ENGLISH = (
    SamplePin(5, "Which unit is 95 in? Please add it."),
    SamplePin(
        9,
        "48 divided by 2 is not 26. Please correct it.",
        "Two tickets cost 48 euros in total, or 26 euros each.",
        "Changed 26 to 24.",
    ),
    SamplePin(
        13,
        "Fix the typo.",
        "Book seats early, becuase the morning train was full.",
        "Corrected “becuase” to “because”.",
        confirmed=True,
    ),
)
KOREAN = (
    SamplePin(5, "95의 단위가 무엇인지 적어 주세요."),
    SamplePin(
        9,
        "48을 2로 나누면 26이 아닙니다. 고쳐 주세요.",
        "Two tickets cost 48 euros in total, or 26 euros each.",
        "26을 24로 고쳤습니다.",
    ),
    SamplePin(
        13,
        "오타를 고쳐 주세요.",
        "Book seats early, becuase the morning train was full.",
        "becuase를 because로 고쳤습니다.",
        confirmed=True,
    ),
)


class DemoOptions(argparse.Namespace):
    """The options of `limn demo` as argparse fills them in."""

    ui_lang: str | None = None
    keep: str | None = None


def parse_demo(argv: Sequence[str]) -> DemoOptions:
    """The options of `limn demo`; wrong usage and --help exit through argparse."""
    parser = argparse.ArgumentParser(
        prog="limn demo",
        description="Open a sample document with three pins in a viewer on this computer. It needs no manuscript, TeX or "
        "Poppler. Press Ctrl+C to stop; the sample and its pins are then deleted.",
    )
    parser.add_argument("--ui-lang", choices=("ko", "en"), help="the viewer's language (default: the browser's)")
    parser.add_argument("--keep", metavar="<dir>", help="use this new or empty folder and keep it afterwards")
    return parser.parse_args(argv, DemoOptions())


@contextmanager
def demo_folder(keep: str | None) -> Generator[Path]:
    """The folder the sample lives in: `keep`, which must be new or empty (ValueError), or a temporary one
    deleted at the end."""
    if keep is None:
        with tempfile.TemporaryDirectory(prefix="limn-demo-") as folder:
            yield Path(folder).resolve()
        return
    folder = Path(keep).expanduser().resolve()
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        raise ValueError("--keep needs a new or empty folder: %s" % folder)
    folder.mkdir(parents=True, exist_ok=True)
    yield folder


def write_original(source: Path, pins: Sequence[SamplePin]) -> None:
    """Write the sample as it was before the agent's edits: each handled line holds its `before` text."""
    lines = split_lines(SAMPLE.read_text(encoding="utf-8"))
    for pin in pins:
        if pin.before is not None:
            lines[pin.line - 1] = pin.before
    source.mkdir()
    (source / SAMPLE.name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def post(base: str, path: str, body: Mapping[str, object], token: str | None = None) -> bytes:
    """One changing request to the demo server -> its answer's body; an answer other than 200 is a RuntimeError."""
    answer = call(base, "POST", path, token, body, REQUEST_TIMEOUT)
    if answer.status != 200:
        raise RuntimeError("the demo server refused %s (HTTP %d)" % (path, answer.status))
    return answer.body


def add_pins(base: str, source: Path, token: AbstractContextManager[str], pins: Sequence[SamplePin]) -> None:
    """Make the sample's pins the way they come about in use: the owner writes three notes, an agent edits the file and
    closes two of them, and the owner confirms one. RuntimeError when the server refuses a step."""
    numbers: list[int] = []
    for pin in pins:
        body = {"file": SAMPLE.name, "lo": pin.line, "hi": pin.line, "note": pin.note}
        number = created_pin(post(base, "/api/pin", body))
        if number is None:
            raise RuntimeError("the demo server did not number a new pin")
        numbers.append(number)
    (source / SAMPLE.name).write_bytes(SAMPLE.read_bytes())
    with token as agent:
        for number, pin in zip(numbers, pins, strict=True):
            if pin.before is None:
                continue
            changes = [{"file": SAMPLE.name, "lo": pin.line, "hi": pin.line}]
            post(base, f"/api/pins/{number}/close", {"reply": pin.reply, "changes": changes}, agent)
            if pin.confirmed:
                post(base, f"/api/pins/{number}/confirm", {})


def leave_caller() -> None:
    """Drop the settings of a server this shell or unit belongs to: the demo must not report readiness as that
    instance, take its address, or offer its token file."""
    for name in [name for name in os.environ if name == "NOTIFY_SOCKET" or name.startswith("LIMN_")]:
        del os.environ[name]


def _stop(_signum: int, _frame: object) -> None:
    """Turn a termination signal or a closed terminal into the exit Ctrl+C takes, so the folder is deleted."""
    raise KeyboardInterrupt


def run_demo(argv: Sequence[str], serve: Serve, agent_token: AgentToken) -> int:
    """`limn demo` -> exit status: serve the sample until Ctrl+C, SIGTERM or a closed terminal (0), or until its pins
    could not be made (1). Raises ValueError for a --keep folder that is in use; a start `serve` refuses exits there."""
    options = parse_demo(argv)
    pins = KOREAN if options.ui_lang == "ko" else ENGLISH
    leave_caller()
    failures: list[Exception] = []
    fillers: list[threading.Thread] = []
    failure: Exception | None = None
    # SIGINT too: a shell script starts a background command with it ignored, and the demo would then never end.
    for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, _stop)
    with demo_folder(options.keep) as folder:
        source, state = folder / "source", folder / "state"
        arguments = ["--manuscript", str(source), "--doc", f"notes=Notes:{SAMPLE.name}", "--state-dir", str(state)]
        arguments += ["--auth", "local", "--label", "Limn demo"]
        if options.ui_lang:
            arguments += ["--ui-lang", options.ui_lang]
        write_original(source, pins)

        def fill(port: int) -> None:
            """Add the pins once the server answers, then say where to look; stop the server when that fails."""
            base = f"http://127.0.0.1:{port}"
            try:
                add_pins(base, source, agent_token(state, AGENT), pins)
            except (RuntimeError, OSError, ValueError, http.client.HTTPException) as error:
                failures.append(error)
                os.kill(os.getpid(), signal.SIGTERM)
                return
            print(f"\nOpen {base}/ in a browser on this computer. Press Ctrl+C to stop.", flush=True)

        def listening(port: int) -> None:
            """Add the pins beside the serving loop, which answers their requests."""
            fillers.append(threading.Thread(target=fill, args=(port,), daemon=True))
            fillers[0].start()

        try:
            serve(arguments, listening)
        except KeyboardInterrupt:
            failure = failures[0] if failures else None  # a step that fails after Ctrl+C is not a failed start
            print()
        finally:
            for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
                signal.signal(name, signal.SIG_IGN)  # a second Ctrl+C must not interrupt deleting the folder
            for filler in fillers:
                filler.join()  # revokes the agent token; one request at most is still open, and it has a time limit
    if failure is not None:
        print("limn: the demo could not start: %s" % failure, file=sys.stderr)
        return 1
    if options.keep:
        print("Kept %s. To open it again:\n  limn serve %s" % (folder, shlex.join(arguments)))
    else:
        print("The demo and its pins were deleted.")
    return 0
