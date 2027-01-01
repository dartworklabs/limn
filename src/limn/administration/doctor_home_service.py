"""The papers of this account's homes, as other servers of this account see them: which documents each one serves, where
people open it, and where its pins are."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from limn.administration.doctor_values import Address, Host, InstanceName
from limn.administration.document_claims_service import DocumentsOf
from limn.administration.instance_config_store import env_get
from limn.platform.json_parse import is_list, is_object
from limn.platform.text import is_text
from limn.runtime.startup import StartupRefused

DOC = "--doc="
_loads: Callable[[str], object] = json.loads


@dataclass(frozen=True)
class PaperHere:
    """A paper on the list of a home: its home, its id, its documents when they are in a folder of this machine, or the
    repository the home fetches and the main file in it, its state folder, and its address, None when nobody said where
    the home is."""

    home: InstanceName
    paper: str
    documents: frozenset[Path]
    repository: tuple[str, str] | None
    state: Path
    address: Address | None


def _base(config: Path, host: Host | None) -> str | None:
    """Where people open the home of a config file, as `limn url` says it."""
    told, auth = env_get(config, "ADDRESS"), env_get(config, "AUTH") or "tailscale"
    outside, names = env_get(config, "TS_PORT"), env_get(config, "PUBLIC_HOSTS")
    if told:
        return told.rstrip("/")
    if auth == "local":
        return "http://127.0.0.1:%s" % env_get(config, "PORT")
    if auth == "tailscale":
        return "https://%s:%s" % (host, outside) if host is not None and outside else None
    return "https://" + names.split(",")[0].strip() if names else None


def _documents(paper: dict[str, object], documents_of: DocumentsOf) -> frozenset[Path]:
    """The documents of one entry of papers.json; none of a paper that was removed or that the home fetches itself."""
    source, root, main, args = (paper.get(key) for key in ("source", "build_root", "main", "serve_args"))
    folder = source.get("folder") if is_object(source) else None
    if paper.get("state") == "removed" or not (is_text(folder) and is_text(root) and is_text(main)):
        return frozenset()
    named = [arg.removeprefix(DOC) for arg in args if is_text(arg) and arg.startswith(DOC)] if is_list(args) else []
    match documents_of(Path(folder).resolve(), named, None, []) if named else StartupRefused(""):
        case list() as served:
            return frozenset(file.resolve() for _key, file in served)
        case StartupRefused():
            return frozenset({(Path(folder) / main).resolve()})


def _repository(paper: dict[str, object]) -> tuple[str, str] | None:
    """The repository of one entry of papers.json that the home fetches itself, as owner/name in small letters, and the
    main file counted from its root."""
    source, main, inside = paper.get("source"), paper.get("main"), paper.get("inside", ".")
    name = source.get("name") if is_object(source) else None
    if paper.get("state") == "removed" or not (is_text(name) and is_text(main) and is_text(inside)):
        return None
    return name.lower(), main if inside == "." else "%s/%s" % (inside, main)


def papers_here(homes: Sequence[Path], host: Host | None, documents_of: DocumentsOf) -> tuple[PaperHere, ...]:
    """Every paper that the homes of these config files have. A list that cannot be read has none: the home's own start
    says what is wrong with it."""
    found: list[PaperHere] = []
    for config in homes:
        base, data = _base(config, host), Path(env_get(config, "STATE_DIR") or "/nonexistent")
        try:
            kept = _loads((data / "papers.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        papers = kept.get("papers") if is_object(kept) else None
        for paper in filter(is_object, papers if is_list(papers) else []):
            documents, repository, name = _documents(paper, documents_of), _repository(paper), paper.get("id")
            if (documents or repository is not None) and is_text(name):
                address = None if base is None else Address("%s/p/%s/" % (base, name))
                state = data / "papers" / name / "state"
                found.append(PaperHere(InstanceName(config.stem), name, documents, repository, state, address))
    return tuple(found)
