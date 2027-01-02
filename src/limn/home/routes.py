"""The home's own paths (docs/handbook/home.md, §HTTP): each with who may ask it and what answers.

A GET changes nothing and asks nobody outside this server. What a person may not do is refused here; a paper's own pages
are refused or answered by its server."""

from collections.abc import Callable
from dataclasses import dataclass
from shlex import quote

from limn.home.adding_service import Added, PaperDesk
from limn.home.agents_service import GOOD_FOR, Agents, NewAgent
from limn.home.catalogue_service import MISSING, Catalogue, Searched
from limn.home.contracts import BackupStanding, CannotDo, Listening, NoPaper, Starting, Stopped
from limn.home.following_service import Followable, Follower
from limn.home.front_http import HomeRequest, HomeRoute, Unsigned, anyone, editors, owners, people
from limn.home.links_routes import LinkAnswers
from limn.home.manuscript_service import manuscripts_below
from limn.home.papers_answer import Json, Reader, Seen, known_pins, may_follow, may_remove, paper_answer, papers_answer
from limn.home.people_routes import readers_fields
from limn.home.readers_service import Adder
from limn.home.request_parse import (
    AddFolder,
    AddRepository,
    add_request,
    asked_repository,
    branch_request,
    build_root,
    redeem_request,
    refresh_request,
)
from limn.home.rules import listed_no_more, paper_of
from limn.home.settings_parse import HomeSettings
from limn.home.summary_parse import Summary
from limn.home.summary_service import Summaries
from limn.home.values import (
    Branch,
    BuildRoot,
    FolderSource,
    GithubSource,
    Login,
    MainFile,
    Paper,
    PaperId,
    ReasonCode,
    RepositoryName,
    RepositoryNumber,
    Source,
    Words,
)
from limn.security.token_parse import TokenRow
from limn.web.answers import accepted
from limn.web.app import Principal
from limn.web.reply import Reply, json_reply

REDEEM = "/api/agents/redeem"
DONE: Json = {"ok": True}
CRASHED = Words("")
NOT_YOURS = CannotDo(ReasonCode("not_allowed"), Words("이 서버의 폴더를 쓰는 논문은 소유자만 바꿀 수 있습니다."))
SHOWN = 20  # files that are named
NO_BACKUP = "핀을 백업하지 못했습니다. 이 서버의 소유자에게 알리세요."


# Named by its source: the package called limn on PyPI is another program.
_CONNECT = "uvx --from git+https://github.com/dartworklabs/limn@v%s limn connect %s --code %s"


@dataclass(frozen=True)
class HomeParts:
    """What the routes answer from. settings is read anew each time; backup says how the last one went; address gives the
    home's address for who asks with this Host; utc_offset how many minutes this server's clock is ahead of UTC, for its
    times have no zone."""

    version: Json
    desk: PaperDesk
    summaries: Summaries
    catalogue: Catalogue
    follower: Follower
    agents: Agents
    links: LinkAnswers
    settings: Callable[[], HomeSettings]
    backup: Callable[[], BackupStanding]
    address: Callable[[str], str]
    utc_offset: Callable[[], int]


def _login(principal: Principal) -> Login:
    """The login of who asks."""
    return Login(principal.actor["login"])


def _owns(principal: Principal) -> bool:
    """Whether the person is an owner of the home."""
    return principal.is_human() and principal.role == "owner"


def _edits(principal: Principal) -> bool:
    """Whether the person may change the list."""
    return principal.is_human() and principal.role in ("editor", "owner")


def _reader(principal: Principal) -> Reader:
    """Who reads the list, as its lines need it."""
    return Reader(_login(principal), _edits(principal), _owns(principal))


def _done(refused: CannotDo | None) -> Reply | CannotDo:
    """The answer of a change that has nothing to say."""
    return json_reply(DONE) if refused is None else refused


@dataclass(frozen=True)
class HomeAnswers:
    """One method for each route."""

    parts: HomeParts

    def version(self, _asked: HomeRequest) -> Reply:
        """GET /api/version."""
        return json_reply(self.parts.version)

    def home(self, asked: HomeRequest) -> Reply:
        """GET /api/home."""
        parts, who, login = self.parts, asked.principal, _login(asked.principal)
        backup, owns = parts.backup(), _owns(who)
        trouble = backup.trouble
        return json_reply(
            {
                "version": parts.version["version"],
                "address": parts.address(asked.host),
                "utc_offset": parts.utc_offset(),
                "me": {
                    "login": login,
                    "name": who.actor["name"],
                    "role": who.role,
                    "picture": who.actor.get("pic"),
                },
                "can": {"add": _edits(who), "access": owns, "connect": _edits(who)},
                "sources": {"github": bool(parts.catalogue.held()), "folders": owns and bool(parts.settings().roots)},
                "agents": len(parts.agents.seen_by(login, False)),
                "backup": {
                    "at": backup.at,
                    "error": None if trouble is None else trouble.words if owns else NO_BACKUP,
                    "reason": None if trouble is None else trouble.reason,
                    "same_disk": owns and backup.same_disk,
                },
            }
        )

    # ------------------------------------------------------------ papers

    def _seen(self, paper: Paper, summary: Summary | None) -> Seen:
        """One paper as it is now, with what its server last said."""
        parts = self.parts
        match parts.desk.reach(paper.id):
            case NoPaper():
                condition = Stopped(CRASHED)
            case Starting() | Listening() | Stopped() as condition:
                pass
        if summary is not None:
            parts.desk.answered(paper.id)
        seen_by = parts.desk.readers.seen_by(paper.id)
        note, fresh = parts.desk.note(paper.id), parts.desk.is_new(paper.id)
        return Seen(paper, condition, summary, note, fresh, seen_by, parts.desk.fetches(paper.id))

    def _in_sight(self, asked: HomeRequest) -> tuple[Paper, ...]:
        """The papers on the list that whoever asks may see."""
        return tuple(paper for paper in self.parts.desk.listed() if asked.sight.sees(paper.id))

    def papers(self, asked: HomeRequest) -> Reply:
        """GET /api/papers: those that whoever asks may see, and no word of the others."""
        listed = self._in_sight(asked)
        said = self.parts.summaries.of([paper.id for paper in listed])
        papers = papers_answer([self._seen(one, said.get(one.id)) for one in listed], _reader(asked.principal))
        return json_reply({**papers, "links": self.parts.links.lines(asked.sight, _owns(asked.principal))})

    def add(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/add."""
        login = _login(asked.principal)
        match accepted(add_request(asked.body)):
            case AddRepository(repository=number, main=main, build_root=root, readers=readers, branch=branch):
                adder = Adder(login, asked.sight, readers)
                added = self.parts.desk.add_repository(number, main, root, adder, branch)
            case AddFolder(folder=folder, main=main, readers=readers):
                added = self.parts.desk.add_folder(folder, main, Adder(login, asked.sight, readers))
        match added:
            case CannotDo():
                return added
            case Added(paper=paper, restored=restored):
                line = paper_answer(self._seen(paper, None), _reader(asked.principal))
                return json_reply({"ok": True, "paper": line, "restored": restored}, 202)

    def retry(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/retry."""
        wanted, root = PaperId(asked.id), asked.body.get("build_root")
        paper = self.parts.desk.paper(wanted)
        folder: BuildRoot | None = None
        if root is not None and paper is not None:
            folder = accepted(build_root(root, paper.main))
        return _done(self.parts.desk.retry(wanted, folder))

    def restart(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/restart."""
        return _done(self.parts.desk.restart(PaperId(asked.id)))

    def refetch(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/refetch."""
        return _done(self.parts.desk.refetch(PaperId(asked.id)))

    def _may_follow(self, asked: HomeRequest) -> CannotDo | None:
        """Why this person may not say what the paper follows. One that is not there is told by who looks for it."""
        paper = self.parts.desk.paper(PaperId(asked.id))
        return NOT_YOURS if paper is not None and not may_follow(paper, _reader(asked.principal)) else None

    def branches(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/branches: what the paper can follow. GitHub is asked now."""
        if (no := self._may_follow(asked)) is not None:
            return no
        match self.parts.follower.look(PaperId(asked.id)):
            case CannotDo() as why:
                return why
            case Followable() as found:
                return json_reply(followable_fields(found))

    def follow(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/follow."""
        if (no := self._may_follow(asked)) is not None:
            return no
        branch = accepted(branch_request(asked.body))
        refused = self.parts.follower.follow(PaperId(asked.id), branch)
        return json_reply(DONE, 202) if refused is None else refused

    def remove(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/papers/<id>/remove. The pins are counted anew: one may have come since the list was read."""
        reader, wanted = _reader(asked.principal), PaperId(asked.id)
        self.parts.summaries.forget(wanted)

        def allow(paper: Paper) -> bool:
            """Whether this person may take it off."""
            said = self.parts.summaries.of((wanted,)).get(wanted)
            return reader.owns or may_remove(paper, reader, known_pins(self._seen(paper, said)))

        return _done(self.parts.desk.remove(wanted, allow))

    # ------------------------------------------------------------ what can be added

    def _placed(self, source: Source, main: MainFile) -> Json:
        """Whether a manuscript is on the list, or was."""
        paper = paper_of(self.parts.desk.registry.now(), source, main)
        gone = paper is not None and listed_no_more(paper)
        return {
            "added": None if paper is None or gone else paper.id,
            "former": paper.id if paper is not None and gone else None,
            "limited": paper is not None and self.parts.desk.readers.limits(paper.id),
        }

    def _repository(self, number: RepositoryNumber) -> GithubSource:
        """The repository of this number as a source, without a name while the home knows none of it."""
        known = self.parts.catalogue.known(number)
        name, branch = (RepositoryName(""), Branch("")) if known is None else (known.name, known.branch)
        return GithubSource(number, name, branch)

    def _closed(self, source: Source, asked: HomeRequest) -> bool:
        """Whether source holds files of a paper that whoever asks may not see: to them it is not there."""
        desk = self.parts.desk
        return desk.readers.closed(desk.registry.now(), source, asked.sight)

    def _starts_with(self, source: Source, asked: HomeRequest) -> Json | None:
        """Who sees a new paper of source when nobody chooses: those who see the papers it shares files with."""
        desk, adder = self.parts.desk, Adder(_login(asked.principal), asked.sight)
        return readers_fields(desk.readers.starts_with(desk.registry.now(), source, adder))

    def refresh(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/sources/refresh: the one request that asks GitHub."""
        wanted = accepted(refresh_request(asked.body))
        if wanted is not None and self._closed(self._repository(wanted.repository), asked):
            return MISSING
        number, branch = (None, None) if wanted is None else (wanted.repository, wanted.branch)
        refused = self.parts.catalogue.refresh(number, branch)
        return json_reply(DONE, 202) if refused is None else refused

    def repositories(self, asked: HomeRequest) -> Reply:
        """GET /api/sources/github."""
        listing = self.parts.catalogue.listing()
        added: dict[RepositoryNumber, int] = {}
        for paper in self._in_sight(asked):
            match paper.source:
                case GithubSource(number=number):
                    added[number] = added.get(number, 0) + 1
                case FolderSource():
                    pass
        return json_reply(
            {
                "checked": listing.checked,
                "busy": listing.busy,
                "problems": [
                    {"owner": p.owner, "reason": p.why.reason, "error": p.why.words} for p in listing.problems
                ],
                "repositories": [
                    {
                        "id": one.number,
                        "name": one.name,
                        "pushed": one.pushed,
                        "private": one.private,
                        "added": added.get(one.number, 0),
                    }
                    for one in listing.repositories
                    if not self._closed(GithubSource(one.number, one.name, one.branch), asked)
                ],
            }
        )

    def manuscripts(self, asked: HomeRequest) -> Reply:
        """GET /api/sources/github/manuscripts. A repository that is not there for whoever asks is answered as one
        nobody ever looked through."""
        wanted = accepted(asked_repository(asked.query))
        number, branch = wanted.repository, wanted.branch
        source = self._repository(number)
        closed = self._closed(source, asked)  # asked of any number: the time it takes tells nobody which one is there
        there = self.parts.catalogue.known(number) is not None and not closed
        searched = self.parts.catalogue.searched(number, branch) if there else Searched()
        found = searched.found
        return json_reply(
            {
                "checked": searched.checked,
                "busy": searched.busy,
                "truncated": found is not None and found.truncated,
                "branch": (branch or source.branch) if there else None,
                "branches": list(searched.branches),
                "error": None if searched.why is None else searched.why.words,
                "reason": None if searched.why is None else searched.why.reason,
                "readers": self._starts_with(source, asked) if there else None,
                "manuscripts": [
                    {"main": one.main, "title": one.title, **self._placed(source, one.main)}
                    for one in (() if found is None else found.manuscripts)
                ],
            }
        )

    def folders(self, asked: HomeRequest) -> Reply:
        """GET /api/sources/folders, for owners: no paper is hidden from them."""
        found = manuscripts_below(self.parts.settings().roots, self.parts.desk.own_places())
        return json_reply(
            {
                "folders": [
                    {
                        "folder": str(one.folder),
                        "main": one.main,
                        "title": one.title,
                        "readers": self._starts_with(FolderSource(one.folder, False), asked),
                        **self._placed(FolderSource(one.folder, False), one.main),
                    }
                    for one in found
                ]
            }
        )

    # ------------------------------------------------------------ agents

    def code(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/agents/code. The command needs no limn on the computer it is for: uvx runs this home's version of it,
        which then offers to install itself."""
        match self.parts.agents.codes.new(_login(asked.principal)):
            case CannotDo() as why:
                return why
            case str() as code:
                address = self.parts.address(asked.host)
                command = _CONNECT % (self.parts.version["version"], quote(address), code)
                return json_reply({"code": code, "expires_in": GOOD_FOR, "address": address, "command": command})

    def agents(self, asked: HomeRequest) -> Reply:
        """GET /api/agents."""
        login, owns = _login(asked.principal), _owns(asked.principal)

        def line(row: TokenRow) -> Json:
            """One agent; a token made with a command on the server belongs to nobody and is named by its name."""
            owner = row.get("owner", "")
            return {
                "id": row["id"],
                "device": row.get("device") or row["name"],
                "owner": owner,
                "owner_name": owner.partition("@")[0],
                "created": row.get("created"),
                "mine": owner == login,
            }

        return json_reply({"agents": [line(row) for row in self.parts.agents.seen_by(login, owns)]})

    def revoke(self, asked: HomeRequest) -> Reply | CannotDo:
        """POST /api/agents/<id>/revoke."""
        who = asked.principal
        return _done(self.parts.agents.take_away(asked.id, _login(who), _owns(who)))

    def redeem(self, sent: Unsigned) -> Reply | CannotDo:
        """POST /api/agents/redeem, which needs no identity: the code is one."""
        asked = accepted(redeem_request(sent.body()))
        match self.parts.agents.redeem(asked.code, asked.device, sent.caller):
            case CannotDo() as why:
                return why
            case NewAgent(id=made, login=login, secret=secret):
                name = login.partition("@")[0]
                address = self.parts.address(sent.host)
                return json_reply({"token": secret, "id": made, "login": login, "name": name, "address": address})


def followable_fields(found: Followable) -> Json:
    """What a paper can follow. unsent is null for one that comes from GitHub already."""
    folder = found.folder
    return {
        "repository": found.repository.name,
        "branch": found.branch,
        "branches": list(found.branches),
        "unsent": None
        if folder is None
        else {
            "commits": folder.unsent.commits,
            "changed": list(folder.unsent.changed[:SHOWN]),
            "changed_count": len(folder.unsent.changed),
            "new": list(folder.unsent.new[:SHOWN]),
            "new_count": len(folder.unsent.new),
        },
    }


def home_routes(answers: HomeAnswers) -> tuple[HomeRoute, ...]:
    """Every path of the home but its page's files and the one that needs no identity."""
    one = "/api/papers/"
    return (
        HomeRoute("GET", "/api/version", None, anyone, answers.version, uses=False),
        HomeRoute("GET", "/api/home", None, anyone, answers.home, uses=False),
        HomeRoute("GET", "/api/papers", None, anyone, answers.papers, uses=False),
        HomeRoute("POST", "/api/papers/add", None, editors, answers.add),
        HomeRoute("POST", one, "/retry", editors, answers.retry),
        HomeRoute("POST", one, "/restart", editors, answers.restart),
        HomeRoute("POST", one, "/refetch", editors, answers.refetch),
        HomeRoute("POST", one, "/branches", editors, answers.branches),
        HomeRoute("POST", one, "/follow", editors, answers.follow),
        HomeRoute("POST", one, "/remove", editors, answers.remove),
        HomeRoute("POST", "/api/sources/refresh", None, editors, answers.refresh),
        HomeRoute("GET", "/api/sources/github", None, editors, answers.repositories),
        HomeRoute("GET", "/api/sources/github/manuscripts", None, editors, answers.manuscripts),
        HomeRoute("GET", "/api/sources/folders", None, owners, answers.folders),
        HomeRoute("POST", "/api/agents/code", None, editors, answers.code),
        HomeRoute("GET", "/api/agents", None, people, answers.agents),
        HomeRoute("POST", "/api/agents/", "/revoke", people, answers.revoke),
    )
