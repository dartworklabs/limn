"""The commands of a home's administrator, `limn home ...` (docs/handbook/home.md, §관리자 명령).

What touches a running home is asked of it over its socket (limn.home.control_application). Its settings and its GitHub
tokens are files it reads each time. Only what cannot be done while it runs is done here, with the home's lock held."""

import argparse
import getpass
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from limn.home.application import home_messages
from limn.home.archive_store import ArchiveUnusable, clear, unpack
from limn.home.clones_service import Clones
from limn.home.contracts import CannotDo
from limn.home.control_application import HomeNotRunning, Json, ask_home, put_back_fields
from limn.home.github_parse import GithubToken
from limn.home.github_service import Github
from limn.home.github_store import add_token, read_tokens, remove_token
from limn.home.launch_service import Folders
from limn.home.links_parse import address_in
from limn.home.manuscript_service import manuscripts_below
from limn.home.papers_store import Registry
from limn.home.readers_service import PaperReaders
from limn.home.restore_service import Restorer
from limn.home.rules import ID_RE, paper_id
from limn.home.settings_parse import CLOCK, BackupPlan, HomeSettings
from limn.home.settings_store import change_settings, read_settings
from limn.home.start_application import LOCK, run_folder
from limn.home.state_service import last_number
from limn.home.values import FolderSource, Moment, PaperId
from limn.platform.files import FolderHold, HeldElsewhere, atomic_write, hold_exclusively
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.platform.values import is_int
from limn.runtime.paths import ACCESS_FILE, PEOPLE_FILE, READERS_FILE
from limn.security.access_store import access_text, read_access
from limn.security.audit import append_audit, audit_action, audit_entry
from limn.security.people_parse import PersonRow
from limn.security.people_store import PeopleUnreadable, add_member, load_people, people_text
from limn.security.readers_service import Readership
from limn.security.readers_store import read_readers
from limn.security.values import Role, role_value

SHOWN = 30  # names of repositories a new token reads
SECRET = re.compile(r"[!-~]{10,500}")
# Reasons whose Korean words name what it is about, which the English of the page does not.
NAMING = frozenset(
    {
        "already_added",
        "link_exists",
        "another_folder",
        "claimed_elsewhere",
        "repository_not_found",
        "token_missing",
        "not_found",
        "backup_failed",
        "restore_failed",
        "import_failed",
    }
)


class HomeCommandRefused(ValueError):
    """Why a command did nothing, in one sentence."""


@dataclass(frozen=True)
class CommandTools:
    """What the commands need of the instances of this account. choose answers the name and the folder of a home, of the
    only one there is when nobody names it; run becomes its server; agreed asks the person at the terminal; origin
    answers the name and the state folder of the instance that has a port."""

    choose: Callable[[str | None], tuple[str, Path]]
    run: Callable[[str], int]
    agreed: Callable[[str, bool], bool]
    origin: Callable[[int], tuple[str, Path] | None]


class Options(argparse.Namespace):
    """The options of every command here."""

    verb: str = ""
    home: str | None = None
    name: str | None = None
    action: str = "list"
    what: str | None = None
    main: str | None = None
    doc: Sequence[str] = ()
    title: str | None = None
    build_root: str | None = None
    git_pull: bool = False
    owners_only: bool = False
    paper: str | None = None
    archive: str = ""
    access: bool = False
    to: str | None = None
    at: str | None = None
    keep_days: int | None = None
    yes: bool = False
    branch: str | None = None


def in_english(answer: Json) -> str:
    """Why the home refused, in the English of its page, with the home's words where they say of what."""
    words, reason = str(answer.get("error")), str(answer.get("reason"))
    english = home_messages().get("reason:" + reason)
    if not is_text(english):
        return words
    return "%s (%s)" % (english.rstrip("."), words) if reason in NAMING else english


def asked(data: Path, question: Json) -> Json:
    """The running home's answer. HomeCommandRefused when it refuses, HomeNotRunning when it does not run."""
    answer = ask_home(data, question)
    if "error" in answer:
        raise HomeCommandRefused(in_english(answer))
    return answer


def _papers(data: Path) -> list[Mapping[str, object]]:
    """The papers of the running home."""
    listed = asked(data, {"do": "papers"}).get("papers")
    return [paper for paper in listed if is_object(paper)] if is_list(listed) else []


def _named(data: Path, wanted: str) -> Mapping[str, object]:
    """The paper of this id."""
    for paper in _papers(data):
        if paper.get("id") == wanted:
            return paper
    raise HomeCommandRefused("no paper '%s' is on the list - limn home papers shows them" % wanted)


def seen_by(paper: object) -> str:
    """Who can open a paper, as the home says it."""
    count = paper.get("seen_by") if is_object(paper) else None
    return "everyone the home lets in" if count is None else "only %s of its people" % count


def _list_papers(data: Path) -> int:
    """`limn home papers`."""
    papers = _papers(data)
    for paper in papers:
        source, state = paper.get("source"), paper.get("state")
        place = (source.get("name") or source.get("folder")) if is_object(source) else ""
        stands = ("up" if paper.get("answers") is True else "starting or down") if state == "ready" else state
        print("%-24s %-16s %s  %s (%s)" % (paper.get("id"), stands, paper.get("title"), place, paper.get("main")))
        if paper.get("seen_by") is not None:
            print("%-24s %s can open it" % ("", seen_by(paper)))
        if is_object(former := paper.get("former")):
            print("%-24s its old address is open: %s" % ("", former.get("url") or "port %s" % former.get("port")))
    if not papers:
        print("no papers yet")
    return 0


def _main_of(folder: Path, options: Options) -> str:
    """The main file the paper begins with: the one named, that of its first document, or the only one there is."""
    if options.main is not None:
        return options.main
    if options.doc:
        return options.doc[0].rsplit(":", 1)[-1]
    found = manuscripts_below((folder,))
    if len(found) == 1:
        return (found[0].folder / found[0].main).relative_to(folder).as_posix()
    names = ", ".join((one.folder / one.main).relative_to(folder).as_posix() for one in found[:10])
    raise HomeCommandRefused(
        "%s holds no manuscript file" % folder if not found else "say which one with --main: %s" % names
    )


def _add(data: Path, options: Options) -> int:
    """`limn home add`."""
    folder = Path(options.what or "").expanduser().resolve()
    if not folder.is_dir():
        raise HomeCommandRefused("no such folder: %s" % folder)
    main = _main_of(folder, options)
    said = asked(data, {"do": "main", "folder": str(folder), "main": main})
    title = options.title or said.get("title") or folder.name
    paper = {
        "id": paper_id(FolderSource(folder, options.git_pull)),
        "state": "ready",
        "source": {"kind": "folder", "folder": str(folder), "pulled": options.git_pull},
        "main": main,
        "build_root": options.build_root or said.get("build_root"),
        "title": title,
        "added_by": _first_owner(data),
        "added_at": _moment(),
        "serve_args": ["--doc=%s" % spec for spec in options.doc],
    }
    alone = {"owners_only": True} if options.owners_only else {}
    added = asked(data, {"do": "add", "paper": paper, **alone}).get("paper")
    print("added: %s, %s" % (added.get("id") if is_object(added) else "?", title))
    print("%s can open it - change that on the page, under ··· beside the paper" % seen_by(added))
    print("its first build goes on - limn home papers shows when it is up")
    return 0


def _moment() -> Moment:
    """This moment as it is stored."""
    return Moment(datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"))


def _first_owner(data: Path) -> str:
    """The owner for whom the administrator acts."""
    for row in _people(data / "access" / PEOPLE_FILE):
        if row.get("role") == "owner":
            return row["login"]
    raise HomeCommandRefused("the home has no owner")


def _remove(data: Path, options: Options, tools: CommandTools) -> int:
    """`limn home remove`. A paper that came from an instance, which has none of the pins given since, needs a yes."""
    wanted = options.paper or ""
    paper = _named(data, wanted)
    former, last = paper.get("former"), paper.get("last")
    port = former.get("port") if is_object(former) else None
    origin = tools.origin(port) if is_int(port) else None
    question = "Take '%s' off the list? Its pins are kept here." % paper.get("title")
    if origin is not None and is_int(last) and (since := last - last_number(origin[1])) > 0:
        question = "%d pin(s) were made since '%s' came here, and it does not have them. %s" % (
            since,
            origin[0],
            question,
        )
    if not tools.agreed(question, options.yes):
        return 1
    asked(data, {"do": "remove", "paper": wanted})
    print("removed: %s - adding the same manuscript again brings its pins back" % wanted)
    if origin is not None:
        print("'%s' can serve it again: limn start %s" % (origin[0], origin[0]))
        print("put its own address back in the repository's .limn/claims.json first, if that was changed")
    return 0


def _settle(data: Path, options: Options, tools: CommandTools) -> int:
    """`limn home settle`."""
    wanted = options.paper or ""
    former = _named(data, wanted).get("former")
    if not is_object(former):
        print("'%s' has no old address" % wanted)
        return 0
    asked(data, {"do": "settle", "paper": wanted})
    print("the old address of '%s' is closed" % wanted)
    port = former.get("port")
    if is_int(port) and (origin := tools.origin(port)) is not None:
        print("free its ports and its tailnet address as well: limn remove %s (its pins stay)" % origin[0])
    return 0


def _roots(data: Path, options: Options) -> int:
    """`limn home roots`."""
    folder = None if options.what is None else Path(options.what).expanduser().resolve()
    if options.action == "list":
        held = read_settings(data)
    elif folder is None:
        raise HomeCommandRefused("limn home roots %s <folder>" % options.action)
    elif options.action == "add":
        if not folder.is_dir() or folder == Path("/"):
            raise HomeCommandRefused("not a folder that can be allowed: %s" % folder)
        kept = (data, read_settings(data).backup.folder)
        if any(folder.is_relative_to(one.resolve()) for one in kept if one is not None):
            raise HomeCommandRefused("the home keeps its own files there, and offers none of them: %s" % folder)
        held = change_settings(data, lambda now: replace(now, roots=(*(r for r in now.roots if r != folder), folder)))
    else:
        if folder not in read_settings(data).roots:
            raise HomeCommandRefused("%s is not among the allowed folders" % folder)
        held = change_settings(data, lambda now: replace(now, roots=tuple(r for r in now.roots if r != folder)))
    for root in held.roots:
        print(root)
    if not held.roots:
        print("no folder is allowed: the page offers GitHub repositories only")
    return 0


def _links(data: Path) -> list[Mapping[str, object]]:
    """The links of the running home."""
    listed = asked(data, {"do": "links"}).get("links")
    return [link for link in listed if is_object(link)] if is_list(listed) else []


def _link(data: Path, options: Options) -> int:
    """`limn home link`. A link is named by its address or by its id."""
    if options.action == "list":
        held = _links(data)
        for link in held:
            print("%-16s %s  %s" % (link.get("id"), link.get("title"), link.get("address")))
            if link.get("seen_by") is not None:
                print("%-16s %s can see it" % ("", seen_by(link)))
        if not held:
            print("no links yet: limn home link add <address> --title <what the list calls it>")
        return 0
    if options.what is None:
        raise HomeCommandRefused("limn home link %s <address>" % options.action)
    if options.action == "remove":
        plain = options.what.rstrip("/")
        found = next((one for one in _links(data) if options.what == one.get("id") or plain == _bare(one)), None)
        if found is None:
            raise HomeCommandRefused("no link '%s' is on the list" % options.what)
        asked(data, {"do": "link_remove", "link": found.get("id"), "login": _first_owner(data)})
        print("removed: %s - what is at %s goes on as it was" % (found.get("title"), found.get("address")))
        return 0
    if address_in(options.what) is None:
        raise HomeCommandRefused("that is no address a browser can open, http://... or https://...: %s" % options.what)
    title = " ".join((options.title or "").split())
    if not title or not title.isprintable():
        raise HomeCommandRefused("say what the list calls it: --title <name>")
    alone = {"owners_only": True} if options.owners_only else {}
    question = {"do": "link_add", "address": options.what, "title": title, "login": _first_owner(data), **alone}
    added = asked(data, question).get("link")
    print("added: %s, %s" % (title, options.what))
    print("%s can see it on the list - who comes in there is decided there" % seen_by(added))
    return 0


def _follow(data: Path, options: Options, tools: CommandTools) -> int:
    """`limn home follow`: shows what would change, and asks when GitHub lacks something the folder has."""
    found = asked(data, {"do": "branches", "paper": options.paper})
    branch, unsent = options.branch or found.get("branch"), found.get("unsent")
    print("%s, branch %s" % (found.get("repository"), branch))
    lacks = False
    for count, files, words in (
        ("commits", None, "commits that were not pushed"),
        ("changed_count", "changed", "changed files that were not committed"),
        ("new_count", "new", "files GitHub does not have"),
    ):
        number = unsent.get(count) if is_object(unsent) else 0
        if number == 0:
            continue
        lacks = True
        print("the folder's branch was never pushed" if number is None else "%s %s" % (number, words))
        names = unsent.get(files) if is_object(unsent) and files is not None else None
        for name in names if is_list(names) else ():
            print("  %s" % name)
    if lacks and not tools.agreed("The paper will lack these until they are pushed. Go on?", options.yes):
        return 1
    asked(data, {"do": "follow", "paper": options.paper, "branch": branch})
    print("fetching: the paper stays open meanwhile, its pins stay, and the folder is left as it is")
    return 0


def _bare(link: Mapping[str, object]) -> str:
    """A link's address without the slash at its end."""
    return str(link.get("address")).rstrip("/")


def _secret() -> str:
    """The token, from the terminal without showing it, or from what is piped in."""
    given = getpass.getpass("GitHub token (not shown): ") if sys.stdin.isatty() else sys.stdin.readline()
    if SECRET.fullmatch(given.strip()) is None:
        raise HomeCommandRefused("that is no token - give it on standard input, in one line")
    return given.strip()


def _github(data: Path, options: Options, tools: CommandTools, github: Github) -> int:
    """`limn home github`. A token is kept after a yes: what it reads is what everybody here can be shown."""
    if options.action == "list":
        held = read_tokens(data)
        for token in held:
            print("%s  %s  added %s" % (token.id, token.owner, token.added_at))
        if not held:
            print("no GitHub token yet: limn home github add <owner>")
        return 0
    if options.what is None:
        raise HomeCommandRefused("limn home github %s <owner>" % options.action)
    if options.action == "remove":
        gone = remove_token(data, options.what)
        if gone is None:
            raise HomeCommandRefused("no token for %s" % options.what)
        print("removed: the token for %s. End it on GitHub too, where it goes on working" % gone.owner)
        return 0
    if re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})", options.what) is None:
        raise HomeCommandRefused("that is no GitHub user or organization: %s" % options.what)
    print(
        "Make a fine-grained token on GitHub: resource owner %s, repository access as you like, permissions\n"
        "Contents: read-only (Metadata comes with it). https://github.com/settings/personal-access-tokens/new"
        % options.what,
        file=sys.stderr,
    )
    secret = _secret()
    match github.repositories(GithubToken("new", options.what, secret, _moment())):
        case CannotDo(reason="github_unreachable"):
            print("limn: warning: GitHub does not answer, so the token was not tried", file=sys.stderr)
        case CannotDo() as why:
            raise HomeCommandRefused(in_english({"error": why.words, "reason": why.reason}))
        case tuple() as seen:
            own = [one.name for one in seen if one.name.lower().startswith(options.what.lower() + "/")]
            print("it reads %d repositories of %s" % (len(own), options.what))
            for name in own[:SHOWN]:
                print("  %s" % name)
            if len(own) > SHOWN:
                print("  and %d more" % (len(own) - SHOWN))
    if not tools.agreed(
        "Editors can connect these, and everyone on the list can then read them. Keep it?", options.yes
    ):
        return 1
    add_token(data, options.what, secret, _moment())
    print("kept, readable by this account alone - renew it by adding it again")
    return 0


def _plan(held: HomeSettings, options: Options) -> HomeSettings:
    """The settings with what the command line changes of the backup."""
    plan = held.backup
    folder = plan.folder if options.to is None else Path(options.to).expanduser().resolve()
    return replace(held, backup=BackupPlan(options.at or plan.at, options.keep_days or plan.keep_days, folder))


def _backup(data: Path, options: Options) -> int:
    """`limn home backup`: make one now, or change when and where they are made."""
    if options.to is None and options.at is None and options.keep_days is None:
        print("made: %s" % asked(data, {"do": "backup"}).get("file"))
        return 0
    if options.at is not None and CLOCK.fullmatch(options.at) is None:
        raise HomeCommandRefused("--at takes a time of day: 03:00")
    if options.keep_days is not None and not 1 <= options.keep_days <= 3650:
        raise HomeCommandRefused("--keep-days takes 1 to 3650")
    if options.to is not None and not Path(options.to).expanduser().is_dir():
        raise HomeCommandRefused("no such folder: %s" % options.to)
    if options.to is not None:
        aside = Path(options.to).expanduser().resolve()
        above = next((root for root in read_settings(data).roots if root.is_relative_to(aside)), None)
        if above is not None:
            raise HomeCommandRefused("no manuscript below the backups' folder can be added: %s is allowed" % above)
    plan = change_settings(data, lambda held: _plan(held, options)).backup
    print("every day at %s, kept %d days, in %s" % (plan.at, plan.keep_days, plan.folder or data / "backups"))
    if plan.folder is None or plan.folder.stat().st_dev == data.stat().st_dev:
        print("that is the disk the pins are on: choose a folder of another disk with --to")
    return 0


def _restore(name: str, data: Path, options: Options, tools: CommandTools) -> int:
    """`limn home restore`."""
    archive = Path(options.archive).expanduser().resolve()
    if not archive.is_file():
        raise HomeCommandRefused("no such file: %s" % archive)
    if options.access:
        return _restore_people(data, archive, options, tools)
    if options.paper is not None and ID_RE.fullmatch(options.paper) is None:
        raise HomeCommandRefused("that is no paper's id: %s" % options.paper)
    what = "the pins of '%s'" % options.paper if options.paper else "the pins of every paper in it"
    if not tools.agreed(
        "Put back %s from %s? What is there now is kept beside it." % (what, archive.name), options.yes
    ):
        return 1
    try:
        back = asked(data, {"do": "restore", "archive": str(archive), "paper": options.paper}).get("papers")
    except HomeNotRunning:
        back = _restore_stopped(name, data, archive, options.paper)
    for one in back if is_list(back) else []:
        if is_object(one):
            print("%s: %s pin(s) back; before: %s" % (one.get("id"), one.get("pins"), one.get("kept") or "nothing"))
            if is_object(added := one.get("added")):
                args = " ".join(str(arg) for arg in serve) if is_list(serve := added.get("serve_args")) else ""
                seen = "limited: see who may open it" if one.get("limited") else "open to everyone the home lets in"
                print("  on the list now, %s: %s %s" % (seen, added.get("place"), args))
    return 0


def _held(data: Path, otherwise: str) -> FolderHold:
    """The home's folder for this command alone. HomeCommandRefused with otherwise while the home runs."""
    match hold_exclusively(data / LOCK):
        case FolderHold() as hold:
            return hold
        case HeldElsewhere():
            raise HomeCommandRefused(otherwise)


def _people(path: Path) -> list[PersonRow]:
    """The people of a people.json, none when it is not there."""
    match load_people(path):
        case PeopleUnreadable(reason=reason):
            raise HomeCommandRefused(reason)
        case list() as rows:
            return rows


def _readers_of(data: Path) -> PaperReaders:
    """Who sees which paper of a home that does not run."""
    access = data / "access"

    def members() -> dict[str, Role] | None:
        """The people on its list."""
        rows = load_people(access / PEOPLE_FILE)
        return None if type(rows) is PeopleUnreadable else {row["login"]: role_value(row.get("role")) for row in rows}

    def record(action: str, by: Mapping[str, object], details: Mapping[str, object]) -> object:
        """Write a change beside the others."""
        return append_audit(access, audit_entry(audit_action(action), by, "cli", details, datetime.now().timestamp()))

    change = Readership(access, members, record)
    return PaperReaders(lambda: read_readers(access / READERS_FILE), change, members, Clones().at)


def _restore_stopped(name: str, data: Path, archive: Path, paper: str | None) -> object:
    """Put papers back into a home that does not run; it does not start meanwhile."""
    held = _held(data, "the home is starting or ending - try again in a moment")
    try:
        restorer = Restorer(
            Folders(data, run_folder(name, data)),
            Registry(data),
            _readers_of(data),
            lambda _paper: nullcontext(),
            lambda _paper: None,
            _moment,
        )
        match restorer(archive, None if paper is None else PaperId(paper)):
            case CannotDo() as why:
                raise HomeCommandRefused(in_english({"error": why.words, "reason": why.reason}))
            case tuple() as back:
                return [put_back_fields(one) for one in back]
    finally:
        held.release()


def _restore_people(data: Path, archive: Path, options: Options, tools: CommandTools) -> int:
    """`limn home restore --access`: the people of a backup whom the list lacks, after a yes. Tokens never come back."""
    held = _held(data, "stop the home first: its list of people is in use")
    fresh, access = data / ".restore", data / "access"
    clear(fresh)
    try:
        unpack(archive, lambda name: fresh / name if name == "access/" + PEOPLE_FILE else None)
        backed_up, now = _people(fresh / "access" / PEOPLE_FILE), _people(access / PEOPLE_FILE)
        here = {row["login"] for row in now}
        lacking = [row for row in backed_up if row["login"] not in here]
        if not lacking:
            print("the list has everybody the backup has")
            return 0
        for row in lacking:
            print("%-10s %s" % (row.get("role"), row["login"]))
        if not tools.agreed(
            "Let these people in again? Leave out who was sent away since with limn member.", options.yes
        ):
            return 1
        for row in lacking:
            name = row.get("name")
            add_member(now, row["login"], str(row.get("role")), name if is_text(name) and name else None)
        access.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(access / PEOPLE_FILE, people_text(now), mode=0o600)
        if read_access(access / ACCESS_FILE).managed != "managed":
            atomic_write(access / ACCESS_FILE, access_text(True, _moment(), _first_owner(data)), mode=0o600)
    except ArchiveUnusable as error:
        raise HomeCommandRefused("the backup cannot be used: %s" % error) from error
    finally:
        clear(fresh)
        held.release()
    print("%d back on the list. Their agents connect anew: tokens do not come back" % len(lacking))
    return 0


def _parser() -> argparse.ArgumentParser:
    """The command line of all of them."""
    ap = argparse.ArgumentParser(prog="limn home", description="Run one address for many papers")
    verbs = ap.add_subparsers(dest="verb", required=True, metavar="<command>")

    def verb(name: str, words: str) -> argparse.ArgumentParser:
        """One command, with the home it is for."""
        sub = verbs.add_parser(name, description=words, help=words)
        sub.add_argument("--home", metavar="NAME", help="the home, when this account has several")
        return sub

    run = verb("run", "Serve a home in this terminal until Ctrl+C")
    run.add_argument("name", nargs="?", help="name of the home")
    verb("papers", "List the papers, where they come from and whether they are up")
    add = verb("add", "Put a folder of this machine on the list as a paper, wherever it is")
    add.add_argument("what", metavar="folder")
    add.add_argument("--main", metavar="FILE", help="its main .tex or .typ file, counted from the folder")
    add.add_argument("--doc", action="append", default=[], metavar="<key>=<name>:<path>", help="a document tab; repeat")
    add.add_argument("--title", help="what the list calls it (default: the manuscript's own title)")
    add.add_argument("--build-root", metavar="DIR", help="the folder a build copies (default: what the sources need)")
    add.add_argument("--git-pull", action="store_true", help="fast-forward the folder's checkout before each rebuild")
    add.add_argument("--owners-only", action="store_true", help="let nobody but owners see it until others are chosen")
    remove = verb("remove", "Take a paper off the list; its pins are kept")
    remove.add_argument("paper", help="its id in the address: /p/<id>/")
    settle = verb("settle", "Close the address a paper had before it was brought in")
    settle.add_argument("paper", help="its id in the address: /p/<id>/")
    link = verb("link", "The other Limns on the list: a name and an address; who runs one goes on running it")
    link.add_argument("action", nargs="?", choices=("list", "add", "remove"), default="list")
    link.add_argument("what", nargs="?", metavar="address")
    link.add_argument("--title", help="what the list calls it")
    link.add_argument("--owners-only", action="store_true", help="show it to nobody but owners until others are chosen")
    follow = verb("follow", "Have a paper come from GitHub where it was a folder here, or from another branch")
    follow.add_argument("paper", help="its id in the address: /p/<id>/")
    follow.add_argument("--branch", metavar="NAME", help="the branch (default: the one it has, or its folder is on)")
    for name, words, what in (
        ("roots", "The folders of this machine whose manuscripts owners may add from the page", "folder"),
        ("github", "The GitHub tokens with which the home reads repositories, one for each owner", "owner"),
    ):
        sub = verb(name, words)
        sub.add_argument("action", nargs="?", choices=("list", "add", "remove"), default="list")
        sub.add_argument("what", nargs="?", metavar=what)
        if name == "github":
            sub.add_argument("--yes", action="store_true", help="do not ask; needed when the token is piped in")
    backup = verb("backup", "Make a backup now; with an option, change when and where the daily one is made")
    backup.add_argument("--to", metavar="DIR", help="the folder for backups, best on another disk")
    backup.add_argument("--at", metavar="HH:MM", help="when it is made each day (default 03:00)")
    backup.add_argument("--keep-days", type=int, metavar="N", help="how long one is kept (default 14)")
    restore = verb("restore", "Put pins back from a backup")
    restore.add_argument("archive", metavar="file", help="a limn-...tar.gz of the backup folder")
    only = restore.add_mutually_exclusive_group()
    only.add_argument("--paper", metavar="ID", help="this paper alone")
    only.add_argument("--access", action="store_true", help="the list of people instead, when it was lost")
    for sub in (remove, follow, restore):
        sub.add_argument("--yes", action="store_true", help="do not ask")
    return ap


def cmd_home(argv: Sequence[str], tools: CommandTools, github: Github | None = None) -> int:
    """`limn home <command>` -> exit status. HomeCommandRefused, HomeNotRunning or OSError says why nothing was done."""
    options = _parser().parse_args(argv, Options())
    name, data = tools.choose(options.home or options.name)
    verbs: dict[str, Callable[[], int]] = {
        "run": lambda: tools.run(name),
        "papers": lambda: _list_papers(data),
        "add": lambda: _add(data, options),
        "remove": lambda: _remove(data, options, tools),
        "settle": lambda: _settle(data, options, tools),
        "link": lambda: _link(data, options),
        "follow": lambda: _follow(data, options, tools),
        "roots": lambda: _roots(data, options),
        "github": lambda: _github(data, options, tools, github or Github()),
        "backup": lambda: _backup(data, options),
        "restore": lambda: _restore(name, data, options, tools),
    }
    return verbs[options.verb]()
