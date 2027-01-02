"""A home put together from its parts and from what the entry point brings of other features."""

import json
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from limn.home.access_application import Callers, HomeAccess, HomeRun, OpenedBy, Seats, home_run, may_have_agents
from limn.home.adding_service import PaperDesk, beside, in_the_way, is_origin, served_by
from limn.home.agents_service import Agents, Codes
from limn.home.backup_service import Backups
from limn.home.catalogue_service import Catalogue
from limn.home.clone_service import GITHUB, Cloner
from limn.home.clones_service import Clones
from limn.home.contracts import CannotDo, Other, OtherHome
from limn.home.control_application import Control, ControlDoor
from limn.home.following_service import Follower
from limn.home.front_http import HomeHandler, HomeWeb, Inside
from limn.home.github_service import API, Github
from limn.home.github_store import FILE as TOKEN_FILE, read_tokens
from limn.home.grants_routes import GrantAnswers, challenge, grant_routes, unsigned_paths
from limn.home.grants_service import Grants
from limn.home.launch_service import Command, Folders, HomeFacts, Launcher, documents_of
from limn.home.links_routes import LinkAnswers, link_routes
from limn.home.links_service import LinkDesk
from limn.home.mending_service import Mender
from limn.home.moving_service import Mover
from limn.home.old_doors_application import OldDoors
from limn.home.page_answer import PAGE_DIR, home_page_answer, read_home_page
from limn.home.papers_store import Registry
from limn.home.peer_service import can_tell, opened_by
from limn.home.people_routes import PeopleAnswers, PeopleParts, people_routes
from limn.home.readers_service import PaperReaders
from limn.home.restore_service import Restorer
from limn.home.routes import REDEEM, HomeAnswers, HomeParts, home_routes
from limn.home.rules import main_below_root
from limn.home.settings_parse import HomeSettings
from limn.home.settings_store import SettingsUnusable, read_settings
from limn.home.state_service import Copier, as_it_was, stamp_of
from limn.home.summary_parse import Summary
from limn.home.summary_service import Summaries
from limn.home.supervisor_service import Supervisor, python_command
from limn.home.tracked_service import untouched
from limn.home.values import (
    FolderSource,
    GithubSource,
    InstanceName,
    Login,
    Moment,
    Paper,
    PaperId,
    Papers,
    ReasonCode,
    Words,
)
from limn.platform.build_turns import BuildTurns
from limn.platform.json_parse import is_object
from limn.platform.tailnet import DirectoryCache, read_directory
from limn.platform.text import is_text
from limn.runtime.activity import RequestActivity
from limn.runtime.config import AccessOptions, UiLang
from limn.security import access
from limn.security.access import hdr_text
from limn.security.application import DoorGuards, SecurityApplication
from limn.security.audit import audit_action
from limn.security.http import MemberDesk, tailnet_rows
from limn.security.people_store import PeopleUnreadable
from limn.security.readers_service import Readership, Sight
from limn.security.token_parse import TokenRow
from limn.web.errors import Messages
from limn.web.reply import Reply

_loads: Callable[[str], object] = json.loads
Recorder = Callable[[str, Mapping[str, object]], object]


@dataclass(frozen=True)
class HomeOptions:
    """What a home is started with. address is where people open it, None when nobody said; key this run's secret between
    the home and its papers' servers; name_of_home what its backups are called after; turns how many builds run at once."""

    folders: Folders
    port: int
    address: str | None
    access: AccessOptions
    ui_lang: UiLang | None
    turns: int
    key: str
    name: str
    version: str
    name_of_home: str = "home"
    github_api: str = API
    github: str = GITHUB
    command: Command = python_command
    opened_by: OpenedBy | None = opened_by if can_tell() else None


@dataclass(frozen=True)
class HomeNeeds:
    """What other features do for a home. claimed answers why another server has a manuscript, or None, given its folder,
    the document arguments of its server, the paper's id and its former address; others names what
    else of this account has it, given the same first two, the repository's name (None for a folder) and the main file
    counted from the repository's root. one_start is a file that all homes of this account lock in turn. create_token makes a token in the folder of the people for the
    agent of a login on a computer, revoke_token ends one by its id; both record it with what they are given. mcp answers a
    message of an agent's program, given the home's address and version, the message, its headers and how to ask the home;
    its status and what goes back come of it."""

    claimed: Callable[[Path, tuple[str, ...], str, str | None], str | None]
    others: Callable[[Path, tuple[str, ...], str | None, str], tuple[Other, ...]]
    one_start: Path
    create_token: Callable[[Path, str, str, Recorder], tuple[TokenRow, str]]
    revoke_token: Callable[[Path, str, Recorder], TokenRow | None]
    mcp: Callable[[str, str, bytes, Callable[[str], str | None], Inside], tuple[int, object | None]]
    tokens_css: str
    font_version: str
    messages: Messages
    shared_file: Callable[[str], Reply | None]
    now: Callable[[], str]
    say: Callable[[str], None]


@dataclass(frozen=True)
class HomeDoor:
    """The checks of one paper's requests, or of the home's own."""

    run: HomeRun
    guards: DoorGuards
    words: Messages

    def settings(self) -> HomeRun:
        """The settings they are made for."""
        return self.run

    def messages(self) -> Messages:
        """The refusals' texts in English."""
        return self.words

    @staticmethod
    def header_text(value: object) -> str:
        """A header's value made fit to be shown."""
        return hdr_text(value)


@dataclass(frozen=True)
class Home:
    """A home that can be started. handler answers a connection to it, doors are the old addresses of its papers."""

    options: HomeOptions
    web: HomeWeb
    desk: PaperDesk
    supervisor: Supervisor
    summaries: Summaries
    doors: OldDoors
    catalogue: Catalogue
    backups: Backups
    control: ControlDoor
    agents: Agents
    mender: Mender
    ending: threading.Event = field(default_factory=threading.Event)

    def handler(self) -> type[HomeHandler]:
        """The handler of the home's own port."""
        return type("HomeRunHandler", (HomeHandler,), {"web": self.web})

    def start(self) -> None:
        """Start the papers' servers, open their old addresses, listen to this machine's commands, watch the clock for the
        next backup, the list for people who left and the papers for those that stopped following GitHub."""
        self.desk.start()
        self.doors.settle()
        threading.Thread(target=self.doors.watch, name="limn-old-doors", daemon=True).start()
        self.control.open()
        threading.Thread(target=self.backups.watch, name="limn-backups", daemon=True).start()
        threading.Thread(target=self.agents.watch, args=(self.ending,), name="limn-agents", daemon=True).start()
        threading.Thread(target=self.mender.watch, args=(self.ending,), name="limn-mender", daemon=True).start()

    def close(self) -> None:
        """End everything that was started, the papers' servers last."""
        self.ending.set()
        self.control.close()
        self.backups.end()
        self.desk.end()
        self.doors.close()
        self.summaries.close()
        self.supervisor.close()

    def busy(self) -> bool:
        """Whether something runs that an update of Limn should wait for: a build, a repository that is fetched, a backup,
        or a command such as an import."""
        builds = BuildTurns(self.options.folders.run / "turns", self.options.turns)
        return self.desk.busy() or self.control.busy() or self.backups.busy() or builds.busy()


def home_messages() -> Messages:
    """The page's English texts, which its refusals use too."""
    document = _loads((PAGE_DIR / "home_en.json").read_text(encoding="utf-8"))
    return {key: text for key, text in document.items() if is_text(text)} if is_object(document) else {}


def known_address(options: HomeOptions, host: str) -> str:
    """The home's address: the one it was given, else what the request's Host makes likely."""
    return options.address or access.remote_base_for(host, options.access.public_hosts, options.port)


def assemble_home(options: HomeOptions, needs: HomeNeeds) -> Home:
    """Put a home together. Nothing is started; PapersUnusable when the list cannot be read."""
    data, folders = options.folders.data, options.folders
    run, kept = home_run(data, options.access, options.ui_lang), HomeAccess()
    security = SecurityApplication(lambda: run, lambda: kept, lambda: kept.people(run.people_file))
    words = {**needs.messages, **home_messages()}
    warned: list[str] = []
    arriving: set[InstanceName] = set()  # instances whose state folder the home holds while it brings them in

    def settings() -> HomeSettings:
        """The administrator's settings; while the file cannot be used no folder is allowed, and the log says so once."""
        try:
            read = read_settings(data)
        except SettingsUnusable as error:
            if warned != [str(error)]:
                warned[:] = [str(error)]
                needs.say("warning: %s - no folder can be connected until it is fixed" % error)
            return HomeSettings()
        warned.clear()
        return read

    def door(paper: PaperId | None) -> HomeDoor:
        """The checks for one paper's requests, or for the home's own."""
        here = run.at(paper)
        return HomeDoor(here, security.door(lambda: here), words)

    def recorded(login: Login) -> Recorder:
        """Writes what a person did to the tokens beside the tokens."""
        return lambda action, details: security.http_audit(audit_action(action), {"login": login}, details)

    def claimed(paper: Paper) -> str | None:
        """Why another server has the paper's manuscript."""
        former = None if paper.former is None else paper.former.url
        return needs.claimed(folders.manuscript(paper), documents_of(paper), paper.id, former)

    def taken(paper: Paper) -> CannotDo | None:
        """Why the home may not serve the paper now: a claim, an instance of this account whose config names the same
        manuscript, or another home that serves it. The config of the one it came from does name it; that one is in the
        way only while it runs."""
        if (words := claimed(paper)) is not None:
            return CannotDo(ReasonCode("claimed_elsewhere"), Words(words))
        origin = paper.origin
        for other in others(paper):
            if in_the_way(paper, other, arriving):
                return served_by(other) if origin is not None and is_origin(origin, other) else beside(other)
        if origin is not None and origin.name not in arriving and not as_it_was(origin):
            needs.say(
                "[%s] the instance it came from may have pins that the paper lacks, in %s - limn home import %s says"
                % (paper.id, origin.state, origin.name)
            )
        return None

    def shared(paper: Paper) -> Path | None:
        """The file whose lock every home of this account takes to start a manuscript that another one lists too."""
        return needs.one_start if any(type(other) is OtherHome for other in others(paper)) else None

    def others(paper: Paper) -> tuple[Other, ...]:
        """What else of this account has its manuscript."""
        match paper.source:
            case GithubSource(name=name):
                repository: str | None = name
            case FolderSource():
                repository = None
        return needs.others(folders.manuscript(paper), documents_of(paper), repository, main_below_root(paper))

    def named(login: Login) -> MemberDesk:
        """The changes of the list of people, made in the name of this owner."""
        warn = needs.say
        return MemberDesk(run.access_dir, security.managed_access, recorded(login), warn)

    def neighbours(there: frozenset[str]) -> Sequence[Mapping[str, object]]:
        """Who is not on the list and might be added: the people tailscale shows this machine, where it brings people."""
        if options.access.auth != "tailscale":
            return ()
        return tailnet_rows(read_directory(time.time(), tailnet).users, there)

    def members() -> Mapping[str, access.Role] | None:
        """The people of the home now, None while their list cannot be used."""
        match security.people_roles():
            case PeopleUnreadable():
                return None
            case Mapping() as roles:
                return roles

    def sight_of(login: Login) -> Sight:
        """Which papers somebody may see now."""
        return Sight(security.readers(), (members() or {}).get(login) == "owner", login)

    change = Readership(
        run.access_dir, members, lambda action, by, details: security.http_audit(audit_action(action), by, details)
    )
    readers, tailnet = PaperReaders(security.readers, change, members, Clones(say=needs.say).at), DirectoryCache()
    cloner = Cloner(data / TOKEN_FILE, options.github)
    catalogue = Catalogue(Github(options.github_api), lambda: read_tokens(data), lambda: Moment(needs.now()))
    hosts, turns = options.access.public_hosts, options.turns
    facts = HomeFacts(options.key, options.port, _provider(options.access), hosts, turns, options.ui_lang)
    launcher = Launcher(folders, facts, taken, cloner.settle, options.command)
    supervisor = Supervisor(launcher, needs.say, shared)
    desk = PaperDesk(
        Registry(data),
        supervisor,
        folders,
        cloner,
        catalogue,
        claimed,
        others,
        settings,
        lambda: Moment(needs.now()),
        readers,
        sight_of,
        needs.say,
    )
    summaries, follower = Summaries(supervisor.condition, options.key), Follower(desk, catalogue)
    mender = Mender(desk, summaries.of, lambda wanted: untouched(folders.checkout(wanted)))
    waiting = Grants()

    def forget_who_left() -> None:
        """Take those who may no longer have agents out of the lists of readers and of the codes that wait."""
        readers.forget_who_left()
        waiting.keep(lambda login: may_have_agents(security.people_roles(), login) is not False)

    agents = Agents(
        Codes(),
        security.current_tokens,
        lambda login, device: needs.create_token(run.access_dir, login, device, recorded(login)),
        lambda wanted, login: needs.revoke_token(run.access_dir, wanted, recorded(login)),
        lambda login: may_have_agents(security.people_roles(), login),
        forget_who_left,
    )
    backups = Backups(
        data,
        options.name_of_home,
        options.version,
        lambda: read_settings(data),
        lambda: kept_papers(folders, desk.registry.now()),
        Copier(folders, supervisor.condition, options.key),
        needs.say,
    )
    page = read_home_page(needs.tokens_css, options.ui_lang, font_version=needs.font_version)
    version: dict[str, object] = {"name": options.name, "version": options.version}
    links = LinkDesk(
        data,
        readers,
        lambda wanted: desk.registry.now().named(wanted) is not None,
        lambda: Moment(needs.now()),
        needs.say,
    )
    link_answers = LinkAnswers(links)
    answers = HomeAnswers(
        HomeParts(
            version,
            desk,
            summaries,
            catalogue,
            follower,
            agents,
            link_answers,
            settings,
            backups.standing,
            lambda host: known_address(options, host),
            lambda: time.localtime().tm_gmtoff // 60,
        )
    )
    grants = GrantAnswers(agents, waiting, lambda host: known_address(options, host))
    callers = Callers(run.access, options.opened_by)

    def left() -> None:
        """End at once what somebody had who was just taken off the list. What cannot be written now is tried again by
        the watch."""
        with suppress(OSError, ValueError):
            agents.end_those_of_who_left()

    people = PeopleAnswers(PeopleParts(security.member_rows, named, readers, desk.registry.now, neighbours, left))
    web = HomeWeb(
        door,
        security.sight,
        callers.opener,
        callers.peer,
        callers.stranger,
        Seats().taken,
        callers.caller,
        access.home_headers,
        facts.provider,
        desk.reach,
        lambda path: home_page_answer(page, path) or needs.shared_file(path),
        (*home_routes(answers), *people_routes(people), *link_routes(link_answers), *grant_routes(grants)),
        {**unsigned_paths(grants), ("POST", REDEEM): answers.redeem},
        lambda host, raw, header, inside: needs.mcp(known_address(options, host), options.version, raw, header, inside),
        lambda host: challenge(known_address(options, host)),
        answers.papers,
        version,
        RequestActivity(),
        lambda paper: None if options.address is None else "%s/p/%s/" % (options.address, paper),
    )
    doors = OldDoors(web, desk.listed, needs.say)
    desk.moved = doors.settle
    restorer = Restorer(folders, desk.registry, readers, desk.apart, desk.begin, lambda: Moment(needs.now()))

    def asked_now(paper: PaperId) -> Summary | None:
        """What a paper's server says this moment."""
        summaries.forget(paper)
        return summaries.of([paper]).get(paper)

    mover = Mover(desk, folders, asked_now, lambda: stamp_of(Moment(needs.now())), arriving)
    control = ControlDoor(folders, Control(folders, desk, backups, restorer, mover, follower, links), needs.say)
    return Home(options, web, desk, supervisor, summaries, doors, catalogue, backups, control, agents, mender)


def kept_papers(folders: Folders, papers: Papers) -> tuple[PaperId, ...]:
    """Every paper that has a state folder, on the list or not."""
    return tuple(paper.id for paper in papers.listed if folders.state(paper.id).is_dir())


def _provider(options: AccessOptions) -> access.AuthProvider:
    """How the home knows people, which is never another home's word."""
    return "tailscale" if options.auth == "home" else options.auth
