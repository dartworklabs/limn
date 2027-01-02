"""How this machine's commands reach a running home: a socket only its account can open, one question and one answer a
connection. What a person in a browser may not do - an instance taken in, a folder nobody allowed - is asked here."""

import json
import socket
import socketserver
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeAlias

from limn.home.adding_service import Added, PaperDesk
from limn.home.backup_service import Backups
from limn.home.contracts import Arrived, CannotDo, Listening
from limn.home.control_parse import (
    AskAdd,
    AskBackup,
    AskBranches,
    Asked,
    AskFollow,
    AskImport,
    AskLinkAdd,
    AskLinkRemove,
    AskLinks,
    AskMain,
    AskPapers,
    AskRemove,
    AskRepository,
    AskRestore,
    AskSettle,
    asked_in,
)
from limn.home.following_service import Followable, Follower
from limn.home.launch_service import Folders
from limn.home.links_service import LinkDesk
from limn.home.manuscript_service import manuscript_at
from limn.home.moving_service import Mover
from limn.home.papers_parse import paper_fields
from limn.home.readers_service import Adder
from limn.home.restore_service import PutBack, Restorer
from limn.home.routes import followable_fields
from limn.home.state_service import last_number
from limn.home.values import FolderSource, GithubSource, Link, Paper
from limn.platform.files import atomic_write
from limn.platform.json_parse import is_object

SOCKET = ".control.sock"  # no paper's id begins with a dot
WHERE = ".home.run"  # in the home's folder: where its socket is while it runs
MOST = 4 << 20  # bytes of a question or an answer
Json: TypeAlias = Mapping[str, object]
_loads: Callable[[str | bytes], object] = json.loads


class HomeNotRunning(ConnectionError):
    """No home answers for the folder."""


@dataclass(frozen=True)
class Control:
    """What the commands can have done."""

    folders: Folders
    desk: PaperDesk
    backups: Backups
    restore: Restorer
    move: Mover
    follower: Follower
    links: LinkDesk

    def answer(self, document: object) -> Json:
        """Do what is asked."""
        asked = asked_in(document)
        if asked is None:
            return {"error": "이 버전의 홈이 모르는 요청입니다.", "reason": "bad_field"}
        return self._done(asked)

    def _done(self, asked: Asked) -> Json:
        """The answer to one question."""
        match asked:
            case AskPapers():
                return {"papers": [self._line(paper) for paper in self.desk.listed()]}
            case AskAdd(paper=paper, readers=readers):
                return self._added(self.desk.put(paper, lambda _id, _before: None, readers))
            case AskMain(folder=folder, main=main):
                found = manuscript_at(folder, main)
                if found is None:
                    return {"error": "그 경로에 원고 파일이 없습니다.", "reason": "main_not_found"}
                return {"title": found.title, "build_root": found.build_root}
            case AskRemove(paper=wanted):
                return _nothing_or(self.desk.remove(wanted, lambda _paper: True))
            case AskSettle(paper=wanted):
                return _nothing_or(self.desk.settle(wanted))
            case AskBackup():
                match self.backups.make():
                    case CannotDo() as why:
                        return _refused(why)
                    case Path() as made:
                        return {"file": str(made)}
            case AskRestore(archive=archive, paper=wanted):
                match self.restore(archive, wanted):
                    case CannotDo() as why:
                        return _refused(why)
                    case tuple() as back:
                        self.desk.moved()
                        return {"papers": [put_back_fields(one) for one in back]}
            case AskImport(arrival=arrival):
                match self.move(arrival):
                    case CannotDo() as why:
                        return _refused(why)
                    case Arrived(paper=paper, kept=kept):
                        return {"paper": self._line(paper), "kept": [str(folder) for folder in kept]}
            case AskRepository(name=name):
                return self._repository(name)
            case AskBranches(paper=wanted):
                match self.follower.look(wanted):
                    case CannotDo() as why:
                        return _refused(why)
                    case Followable() as found:
                        return followable_fields(found)
            case AskFollow(paper=wanted, branch=branch):
                return _nothing_or(self.follower.follow(wanted, branch))
            case AskLinks():
                return {"links": [self._link(link) for link in self.links.listed()]}
            case AskLinkAdd(title=title, address=address, login=login, readers=readers):
                match self.links.add(title, address, Adder(login, None, readers)):
                    case CannotDo() as why:
                        return _refused(why)
                    case Link() as link:
                        return {"link": self._link(link)}
            case AskLinkRemove(link=wanted, login=login):
                return _nothing_or(self.links.remove(wanted, login))

    def _link(self, link: Link) -> Json:
        """One link."""
        seen_by = self.links.readers.seen_by(link.id)
        return {"id": link.id, "title": link.title, "address": link.address, "seen_by": seen_by}

    def _repository(self, name: str) -> Json:
        """The repository GitHub has under this name, asked now."""
        catalogue = self.follower.catalogue
        why = catalogue.refresh(None)
        catalogue.wait_idle(60)
        for one in catalogue.numbers().values():
            if one.name.lower() == name.lower():
                return {"number": one.number, "name": one.name, "branch": one.branch}
        if why is not None:
            return _refused(why)
        return {"error": "GitHub 토큰으로 그 저장소를 읽을 수 없습니다: %s" % name, "reason": "repository_not_found"}

    def _added(self, added: Added | CannotDo) -> Json:
        """A paper that was put on the list, its server started."""
        match added:
            case CannotDo() as why:
                return _refused(why)
            case Added(paper=paper, restored=restored):
                self.desk.begin(paper.id)
                return {"paper": self._line(paper), "restored": restored}

    def _line(self, paper: Paper) -> Json:
        """One paper, with whether it answers and the last number its pins have: None when that cannot be read, which is
        no reason to say nothing of the others."""
        answers = type(self.desk.reach(paper.id)) is Listening
        try:
            last = last_number(self.folders.state(paper.id))
        except OSError:
            last = None
        return {**paper_fields(paper), "answers": answers, "last": last, "seen_by": self.desk.readers.seen_by(paper.id)}


def put_back_fields(one: PutBack) -> Json:
    """A paper that came back."""
    added = None if one.added is None else {"place": _place(one.added), "serve_args": list(one.added.serve_args)}
    return {
        "id": one.paper,
        "pins": one.pins,
        "kept": None if one.kept is None else str(one.kept),
        "added": added,
        "limited": one.limited,
    }


def _place(paper: Paper) -> str:
    """The repository or the folder of a paper."""
    match paper.source:
        case GithubSource(name=name):
            return name
        case FolderSource(folder=folder):
            return str(folder)


def _refused(why: CannotDo) -> Json:
    """Why nothing was done."""
    return {"error": why.words, "reason": why.reason}


def _nothing_or(why: CannotDo | None) -> Json:
    """An empty answer, or why not."""
    return {} if why is None else _refused(why)


class _Listener(socketserver.ThreadingUnixStreamServer):
    """The socket's server."""

    daemon_threads: bool = True


@dataclass
class ControlDoor:
    """The socket of a running home."""

    folders: Folders
    control: Control
    say: Callable[[str], None]
    _server: _Listener | None = None
    _asked: int = 0  # questions being answered now
    _guard: threading.Lock = field(default_factory=threading.Lock)

    def busy(self) -> bool:
        """Whether a command is being carried out."""
        with self._guard:
            return self._asked > 0

    def _counted(self, step: int) -> None:
        """Count a question that came, or one that was answered."""
        with self._guard:
            self._asked += step

    def open(self) -> None:
        """Listen, and leave word where. The home's folder is held by this process, so what is there is a dead one's."""
        path, control, say, counted = self.folders.run / SOCKET, self.control, self.say, self._counted

        class Connection(socketserver.StreamRequestHandler):
            """One question."""

            def handle(self) -> None:
                """Read it, and answer it. A fault is one line here and one there, and the home goes on."""
                counted(1)
                try:
                    said = control.answer(_loads(self.rfile.readline(MOST)))
                except Exception as error:  # noqa: BLE001 - whatever it is, the command must hear of it
                    say("a command failed: %s: %s" % (type(error).__name__, error))
                    said = {"error": "%s: %s" % (type(error).__name__, error), "reason": "unexpected"}
                finally:
                    counted(-1)
                self.wfile.write(json.dumps(said, ensure_ascii=True).encode() + b"\n")

        path.unlink(missing_ok=True)
        self._server = _Listener(str(path), Connection)
        path.chmod(0o600)
        threading.Thread(target=self._server.serve_forever, args=(0.1,), name="limn-control", daemon=True).start()
        atomic_write(self.folders.data / WHERE, str(path) + "\n", 0o600, settled=False)

    def close(self) -> None:
        """Listen no more."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            (self.folders.run / SOCKET).unlink(missing_ok=True)
            (self.folders.data / WHERE).unlink(missing_ok=True)


def ask_home(data: Path, question: Json) -> Mapping[str, object]:
    """What the running home of the folder data answers. HomeNotRunning when none does."""
    try:
        path = (data / WHERE).read_text(encoding="utf-8").strip()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(path)
            connection.sendall(json.dumps(question, ensure_ascii=True).encode() + b"\n")
            with connection.makefile("rb") as lines:
                line = lines.readline(MOST)
    except (FileNotFoundError, ConnectionRefusedError) as error:
        raise HomeNotRunning("the home of %s is not running" % data) from error
    answer = _loads(line) if line else None
    if not is_object(answer):
        raise HomeNotRunning("the home of %s ended before it answered" % data)
    return answer
