"""`limn home import`: an instance of this account becomes a paper of a home (docs/handbook/home.md, §쓰던 인스턴스 옮기기).

Its state folder and its config stay as they are. Until the home says that it has every pin, the instance can go on."""

import argparse
import contextlib
import io
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration import token_files, token_state
from limn.administration.document_claims_application import served_documents
from limn.administration.document_claims_service import repository_root
from limn.administration.home_setup_application import ACCESS, Manage, chosen_home, is_home
from limn.administration.instance_config_store import CliError, check_instance_name
from limn.administration.member_state import load_people_file
from limn.administration.targets import cli_audit, instance_state_dir
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.runtime.args import ServeOptions, serve_parser
from limn.runtime.startup import StartupRefused, git_remote_url
from limn.security.access import load_tokens
from limn.security.people_parse import PersonRow
from limn.security.people_store import MemberChange, add_member, people_transaction
from limn.security.token_parse import TokenRow

Answer = Mapping[str, object]
GITHUB_REMOTE = re.compile(
    r"(?:https://(?:[^/@]*@)?github\.com/|(?:ssh://)?git@github\.com[:/])([^/]+/[^/]+?)(?:\.git)?/?"
)
# What an instance served that a paper's server takes as it is, with the option that says it.
KEPT = ("label", "accent", "ui_lang", "dpi", "float_envs", "build_timeout", "tex_image", "pdfjs_dir")


@dataclass(frozen=True)
class HomeTools:
    """What a command of a home needs besides the files. manage runs the instance manager, capture answers what it
    prints; ask puts a question to the running home of a folder (ValueError when it refuses, ConnectionError when it is not
    there to answer); tally counts the pins of a state folder; active says
    whether an instance runs."""

    manage: Manage
    capture: Callable[[Sequence[str]], str]
    ask: Callable[[Path, Answer], Answer]
    tally: Callable[[Path], Mapping[str, object]]
    active: Callable[[str], bool]


@dataclass(frozen=True)
class Leaving:
    """An instance as it goes to a home: what it serves, where its pins are, and how it was reached."""

    name: str
    manuscript: Path
    main: str
    documents: int
    serve_args: tuple[str, ...]
    title: str
    pulled: bool
    state: Path
    port: int
    url: str | None
    headerless: bool
    refused: tuple[str, ...]


class ImportOptions(argparse.Namespace):
    """The options of `limn home import`."""

    home: str | None = None
    instance: str = ""
    with_people: bool = False
    clone: bool = False
    owners_only: bool = False
    pins: str | None = None
    yes: bool = False


def _options_of(argv: Sequence[str]) -> ServeOptions:
    """The server options of an instance."""
    options = ServeOptions("")
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            parsed, _unknown = serve_parser("", "", "").parse_known_args(argv, options)
    except SystemExit as error:
        raise CliError("the instance's own options cannot be read - limn run says why") from error
    return parsed


def _not_taken(options: ServeOptions) -> tuple[str, ...]:
    """What the instance does that no paper of a home may: run a program of the manuscript outside a container."""
    found: list[str] = []
    if options.doc_build:
        found.append("a figure document's build command (DOC_BUILDS) runs the repository's own program on this machine")
    if options.tex == "host":
        found.append("--tex host builds with this machine's TeX, outside a container")
    return tuple(found)


def leaving(name: str, tools: HomeTools) -> Leaving:
    """What the instance's config says of it. CliError when it serves nothing."""
    check_instance_name(name)
    if is_home(name):
        raise CliError("'%s' is a home itself" % name)
    line = tools.capture(["run", name]).splitlines()
    options = _options_of(line[2:])
    manuscript = Path(options.manuscript).resolve()
    match served_documents(manuscript, options.doc, options.main, options.doc_build):
        case StartupRefused() as refused:
            raise CliError(refused.message)
        case list() as served:
            pass
    if not served:
        raise CliError("'%s' serves no document" % name)
    main = served[0][1].resolve().relative_to(manuscript).as_posix()
    docs = options.doc or ["main=본문:.::%s" % main]
    unset, kept = ServeOptions(""), list[str]()
    for spec in docs:
        kept.append("--doc=%s" % spec)
    for pair in options.pair:
        kept.append("--pair=%s" % pair)
    for key in KEPT:
        if vars(options)[key] != vars(unset)[key]:
            kept.append("--%s=%s" % (key.replace("_", "-"), vars(options)[key]))
    url = tools.capture(["url", name]).strip()
    if options.port is None:
        raise CliError("'%s' has no port" % name)
    return Leaving(
        name=name,
        manuscript=manuscript,
        main=main,
        documents=len(docs),
        serve_args=tuple(kept),
        title=options.label or manuscript.name,
        pulled=options.git_pull,
        state=instance_state_dir(name).resolve(),
        port=options.port,
        url=None if url.startswith("http://127.0.0.1") else url or None,
        headerless=options.auth in (None, "tailscale") and options.agent_loopback is not False,
        refused=_not_taken(options),
    )


def _source(one: Leaving, clone: bool, data: Path, tools: HomeTools) -> dict[str, object]:
    """Where the paper's manuscript is: the instance's own folder, or a fresh clone of its repository."""
    if not clone:
        return {"source": {"kind": "folder", "folder": str(one.manuscript), "pulled": one.pulled}, "state": "ready"}
    root = repository_root(one.manuscript)
    url = None if root is None else git_remote_url(root)
    found = None if url is None else GITHUB_REMOTE.fullmatch(url)
    if root is None or found is None:
        raise CliError("--clone: %s is no clone of a GitHub repository" % one.manuscript)
    said = tools.ask(data, {"do": "repository", "name": found[1]})
    return {
        "source": {"kind": "github", "number": said["number"], "name": said["name"], "branch": said["branch"]},
        "inside": one.manuscript.relative_to(root.resolve()).as_posix(),
        "state": "connecting",
    }


def first_owner(data: Path) -> str:
    """The login of an owner of the home, for whom a command of its administrator acts."""
    for row in load_people_file(data / ACCESS):
        if row.get("role") == "owner":
            return row["login"]
    raise CliError("nobody in %s is an owner" % (data / ACCESS))


def confirmed(question: str, yes: bool) -> bool:
    """Whether the person at the terminal agrees. Without one only --yes does."""
    if yes:
        return True
    if not sys.stdin.isatty():
        raise CliError("nothing was done: say --yes to do it")
    print("%s [y/N] " % question, end="", flush=True)
    return sys.stdin.readline().strip().lower() in ("y", "yes")


def _shown(one: Leaving, tally: Mapping[str, object], people: Sequence[Mapping[str, object]], tokens: int) -> None:
    """Say what will come and what will not."""
    print("instance     %s (%s)" % (one.name, one.url or "http://127.0.0.1:%d/" % one.port))
    print("manuscript   %s, %d document(s), first %s" % (one.manuscript, one.documents, one.main))
    print("pins         %s, %s open, in %s" % (tally["pins"], tally["open"], one.state))
    print("tokens       %d, good for this paper alone afterwards" % tokens)
    print("people       %s" % (", ".join("%s (%s)" % (p["login"], p.get("role")) for p in people) or "none listed"))


def _take_people(data: Path, people: Sequence[Mapping[str, object]]) -> list[str]:
    """Put the instance's people on the home's list who are not there. An owner of one paper does not own them all."""
    added: list[str] = []

    def step(rows: list[PersonRow]) -> tuple[None, list[MemberChange]]:
        """Add those who are missing."""
        changes: list[MemberChange] = []
        here = {row["login"] for row in rows}
        for person in people:
            login, role, name = str(person["login"]), person.get("role"), person.get("name")
            if login in here or role not in ("owner", "editor", "viewer"):
                continue
            _row, change = add_member(rows, login, "editor" if role == "owner" else str(role), str(name or "") or None)
            changes.append(change)
            added.append(login)
        return None, changes

    people_transaction(data / ACCESS, step, cli_audit(data / ACCESS))
    return added


def _agent_file(one: Leaving, data: Path, paper: str) -> str | None:
    """Give agents of this machine, which came without a token, one for the paper: a home lets nobody in without. The
    file's path, or None when there is one already."""
    path = token_files.token_file_path(one.name)
    if not one.headerless or path.exists():
        return None
    if (refusal := token_files.repository_refusal(path)) is not None:
        print("limn: warning: no token was made for the agents of this machine: %s" % refusal, file=sys.stderr)
        return None
    access = data / ACCESS
    entry, plain = token_state.token_create(access, None, cli_audit(access), token_state.ForPaper(paper))
    try:
        token_files.write_token_file(path, plain, replace=False)
    except OSError:
        token_state.token_revoke(access, entry["id"], cli_audit(access))
        raise
    return str(path)


def cmd_home_import(argv: Sequence[str], tools: HomeTools) -> int:
    """`limn home import` -> exit status."""
    ap = argparse.ArgumentParser(
        prog="limn home import",
        description="Bring an instance of this account into a home as one of its papers, with its pins. The instance is "
        "stopped; its folder and its config stay as they are, and its old address keeps working through the home.",
    )
    ap.add_argument("instance", help="name of the instance")
    ap.add_argument("--home", metavar="NAME", help="the home, when this account has several")
    ap.add_argument("--with-people", action="store_true", help="add its people to the home's list; an owner as editor")
    ap.add_argument("--clone", action="store_true", help="fetch the repository anew instead of using the folder")
    ap.add_argument(
        "--owners-only", action="store_true", help="let nobody but the home's owners see it until others are chosen"
    )
    ap.add_argument(
        "--pins",
        choices=("home", "instance"),
        help="whose pins the paper gets when it was in the home before and each side has some of its own; the others stay "
        "in their folder",
    )
    ap.add_argument("--yes", action="store_true", help="do not ask")
    options = ap.parse_args(argv, ImportOptions())
    home, data = chosen_home(options.home)
    one = leaving(options.instance, tools)
    tally = tools.tally(one.state)
    people = load_people_file(one.state) if one.state.is_dir() else []
    tokens: list[TokenRow] = load_tokens(one.state, strict=True) if one.state.is_dir() else []
    _shown(one, tally, people, len(tokens))
    if one.refused:
        raise CliError("a home cannot take it: %s" % "; ".join(one.refused))
    tools.ask(data, {"do": "papers"})  # it runs
    paper = {
        "id": one.name[:40],
        "main": one.main,
        "build_root": ".",
        "title": one.title,
        "added_by": first_owner(data),
        "added_at": token_state.now_str(),
        "serve_args": list(one.serve_args),
        "former": {"url": one.url, "port": one.port},
        **_source(one, options.clone, data, tools),
    }
    if not confirmed("Stop '%s' and bring it into '%s'?" % (one.name, home), options.yes):
        return 1
    ran = tools.active(one.name)
    if (status := tools.manage(["stop", one.name])) != 0:
        return status
    tally = tools.tally(one.state)  # nobody adds a pin any more
    print("bringing it in - its first build there may take some minutes", flush=True)
    question = {
        "do": "import",
        "paper": paper,
        "instance": one.name,
        "state": str(one.state),
        **({} if options.pins is None else {"whose": options.pins}),
        **({"owners_only": True} if options.owners_only else {}),
    }
    try:
        taken = tools.ask(data, {**question, "pins": tally["pins"], "open": tally["open"]})
    except ConnectionError as lost:
        raise CliError(
            "the home ended before it said whether '%s' came in. Start it and give this command again: it goes on where "
            "it was. To leave it: limn home papers, and when it is not there, limn start %s" % (one.name, one.name)
        ) from lost
    except ValueError as why:
        again = ran and tools.manage(["start", one.name, "--no-serve"]) == 0
        now = "runs again" if again else "is stopped" if ran else "is as it was"
        raise CliError("%s\n      '%s' %s" % (why, one.name, now)) from why
    _arrived(one, home, options.with_people, data, taken["paper"], tokens, people, tools)
    kept = taken.get("kept")
    for folder in kept if is_list(kept) else ():
        print("  the pins the home had of it before are kept in %s" % folder)
    if options.pins == "home":
        print("  the instance's own pins stay in %s" % one.state)
    return 0


def _arrived(
    one: Leaving,
    home: str,
    with_people: bool,
    data: Path,
    paper: object,
    tokens: Sequence[TokenRow],
    people: Sequence[Mapping[str, object]],
    tools: HomeTools,
) -> None:
    """Take the tokens and people over, and say what is left to do."""
    wanted = paper.get("id") if is_object(paper) else None
    if not is_text(wanted):
        raise CliError("the home's answer names no paper")
    token_state.tokens_adopt(data / ACCESS, tokens, wanted, cli_audit(data / ACCESS))
    added = _take_people(data, people) if with_people else []
    file = _agent_file(one, data, wanted)
    address = tools.capture(["url", home]).strip().rstrip("/")
    print("\n'%s' is a paper of '%s' now: %s/p/%s/" % (one.name, home, address, wanted))
    count = paper.get("seen_by") if is_object(paper) else None
    seen = "everyone the home lets in" if count is None else "only %s of its people" % count
    print("  %s can open it - change that on the page, under ··· beside the paper" % seen)
    if added:
        print("  people added: %s" % ", ".join(added))
    here = {row["login"] for row in load_people_file(data / ACCESS)}
    if missing := [str(person["login"]) for person in people if person["login"] not in here]:
        print(
            "  not on the home's list: %s - to let them in: limn member add %s <login> --role editor"
            % (", ".join(missing), home)
        )
    if file is not None:
        print("  agents of this machine need a token now: %s" % file)
    print("  the old address keeps working until: limn home settle %s" % wanted)
    print("  to go back: limn home remove %s, then limn start %s" % (wanted, one.name))
    print("  in the repository's AGENTS.md and .limn/claims.json, put the new address in place of the old one:")
    print("    %s/p/%s/" % (address, wanted))
