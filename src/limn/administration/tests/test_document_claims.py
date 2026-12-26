"""Document claims (docs/adr/0058-document-claims.md): the repository's `.limn/claims.json` names the instance that
serves each document, and a start that would serve a document another instance claims is refused.

The rules (document_claims_rules) are pure and checked on values; the parser (document_claims_parse) on bytes; the
service (document_claims_service) on real folders - a repository is a folder holding a `.git` with a HEAD, as the
service looks for it, so no git process runs here.

Run: uv run pytest -q src/limn/administration/tests/test_document_claims.py
"""

import json
import os
import shutil
import unicodedata
from argparse import Namespace
from pathlib import Path

import pytest

from limn.administration.document_claims_application import main as command
from limn.administration.document_claims_parse import (
    CLAIMS_MAX_BYTES,
    ClaimsMalformed,
    document_path,
    origin_text,
    parse_claims,
    parse_origin,
)
from limn.administration.document_claims_rules import (
    ClaimedElsewhere,
    ClaimedHere,
    ClaimedOnThisMachine,
    DocumentClaims,
    DocumentKey,
    DocumentPath,
    Host,
    InstanceClaim,
    InstanceName,
    Origin,
    OwnAddresses,
    Port,
    ServedDocument,
    Sibling,
    Unclaimed,
    blocks,
    claimable,
    here,
    judge,
    judge_all,
)
from limn.administration.document_claims_service import (
    CLAIMS_REFUSED_STATUS,
    ClaimsAtStart,
    ClaimsRead,
    ClaimsUnusable,
    NoClaimsFile,
    NoRepository,
    read_claims,
    repository_root,
    startup_claims,
)

from helpers_folder_names import two_spellings

HERE_URL = "https://box.example.ts.net:18011/"
OTHER_URL = "https://host.example.ts.net:18011/"
SIBLING_URL = "https://box.example.ts.net:18012/"
PUBLIC_URL = "https://review.example.org/"


def origin(url: str) -> Origin:
    """The origin of a URL the tests know is valid."""
    got = parse_origin(url)
    assert isinstance(got, Origin), got
    return got


def claims_bytes(*instances: dict[str, object], fmt: str = "limn-claims/1") -> bytes:
    """A claims file holding the given instance entries."""
    return json.dumps({"format": fmt, "instances": list(instances)}).encode()


# ---------------------------------------------------------------- origins and paths


class TestOrigin:
    """A claim URL is compared as an origin: scheme, lower-case host, port with the scheme's default."""

    def test_path_slash_case_and_default_port_do_not_count(self):
        assert origin("HTTPS://Host.Example.TS.NET:443/some/path") == origin("https://host.example.ts.net")
        assert origin("http://host.example.ts.net/") == Origin("http", Host("host.example.ts.net"), Port(80))
        assert origin("https://host.example.ts.net.:18011") == origin(OTHER_URL)
        assert origin("https://[::1]:8443/") == Origin("https", Host("::1"), Port(8443))

    def test_origin_text_is_a_url_a_person_can_paste(self):
        assert origin_text(origin("https://Host.example.ts.net:443/x")) == "https://host.example.ts.net/"
        assert origin_text(origin(OTHER_URL)) == OTHER_URL
        assert origin_text(origin("https://[::1]:8443")) == "https://[::1]:8443/"

    @pytest.mark.parametrize(
        "url",
        [
            "https://<device>.<tailnet>.ts.net:18011/",  # the placeholder limn url prints without tailscale
            "ftp://host.example.ts.net/",
            "https://alice@host.example.ts.net/",
            "https://host.example.ts.net/?q=1",
            "https://host.example.ts.net/#top",
            "https://host.example.ts.net:0/",
            "https://host.example.ts.net:99999/",
            "https://-bad.example/",
            "https://host .example/",
            "host.example.ts.net:18011",
            "",
            None,
            18011,
        ],
    )
    def test_refused_urls(self, url):
        assert isinstance(parse_origin(url), ClaimsMalformed)


class TestDocumentPath:
    """A claimed document is named relative to the repository root, in canonical POSIX form."""

    def test_canonical_relative_paths_pass(self):
        assert document_path("paper/main.tex") == "paper/main.tex"
        assert document_path("figures/figures.limnmap.json") == "figures/figures.limnmap.json"

    @pytest.mark.parametrize(
        "path",
        ["/abs/main.tex", "./main.tex", "paper/../main.tex", "paper//main.tex", "paper/", "a\\b.tex", "a\x00b", ""],
    )
    def test_refused_paths(self, path):
        assert isinstance(document_path(path), ClaimsMalformed)


# ---------------------------------------------------------------- the file


class TestParseClaims:
    """parse_claims recognizes a limn-claims/1 file completely or says why it cannot be used."""

    def test_a_file_parses_with_unknown_names_ignored(self):
        raw = json.dumps(
            {
                "format": "limn-claims/1",
                "note": "kept for people",
                "instances": [
                    {"url": OTHER_URL, "label": "Paper", "documents": ["paper/main.tex"], "since": "2026"},
                    {"url": HERE_URL, "documents": []},
                ],
            }
        ).encode()
        got = parse_claims(raw)
        assert got == DocumentClaims(
            (
                InstanceClaim(origin(OTHER_URL), "Paper", frozenset({DocumentPath("paper/main.tex")})),
                InstanceClaim(origin(HERE_URL), None, frozenset()),
            )
        )

    @pytest.mark.parametrize(
        ("raw", "why"),
        [
            (b"\xef\xbb\xbf" + claims_bytes(), "byte order mark"),
            (b"\xff", "UTF-8"),
            (b"{", "JSON"),
            (b'{"format": "limn-claims/1", "format": "limn-claims/1", "instances": []}', "repeats"),
            (b'{"format": "limn-claims/1", "instances": [NaN]}', "NaN"),
            (claims_bytes(fmt="limn-claims/2"), "format"),
            (b'{"format": "limn-claims/1"}', "instances"),
            (b'{"format": "limn-claims/1", "instances": {}}', "instances"),
            (claims_bytes("x"), "object"),
            (claims_bytes({"url": OTHER_URL}), "documents"),
            (claims_bytes({"url": OTHER_URL, "documents": [1]}), "document"),
            (claims_bytes({"url": OTHER_URL, "label": "", "documents": []}), "label"),
            (claims_bytes({"url": OTHER_URL, "label": "a\nb", "documents": []}), "label"),
            (claims_bytes({"url": OTHER_URL, "label": "x" * 81, "documents": []}), "label"),
            (claims_bytes({"url": "https://<device>.<tailnet>.ts.net:18011/", "documents": []}), "host"),
            (
                claims_bytes({"url": OTHER_URL, "documents": []}, {"url": OTHER_URL + "x", "documents": []}),
                "two entries",
            ),
            (
                claims_bytes({"url": OTHER_URL, "documents": ["a.tex"]}, {"url": HERE_URL, "documents": ["a.tex"]}),
                "claimed by",
            ),
            (b" " * (CLAIMS_MAX_BYTES + 1), "larger"),
        ],
    )
    def test_unusable_files_say_why(self, raw, why):
        got = parse_claims(raw)
        assert isinstance(got, ClaimsMalformed), got
        assert why in got.reason


# ---------------------------------------------------------------- the rules


CLAIMS = DocumentClaims(
    (
        InstanceClaim(origin(HERE_URL), "Here", frozenset({DocumentPath("paper/main.tex")})),
        InstanceClaim(origin(OTHER_URL), "Elsewhere", frozenset({DocumentPath("paper/review.tex")})),
        InstanceClaim(origin(SIBLING_URL), None, frozenset({DocumentPath("paper/cover.tex")})),
    )
)
OWN = OwnAddresses(frozenset({origin(HERE_URL)}), frozenset({Host("box.example.ts.net")}), ())


def served(key: str, path: str | None) -> ServedDocument:
    """A served document."""
    return ServedDocument(DocumentKey(key), DocumentPath(path) if path else None)


class TestJudge:
    """One verdict per document; a start is refused when any document is claimed by another instance."""

    def test_the_four_verdicts(self):
        assert judge(CLAIMS, served("main", "paper/main.tex"), OWN) == ClaimedHere(CLAIMS.instances[0])
        assert judge(CLAIMS, served("rr", "paper/review.tex"), OWN) == ClaimedElsewhere(CLAIMS.instances[1])
        assert judge(CLAIMS, served("cl", "paper/cover.tex"), OWN) == ClaimedOnThisMachine(CLAIMS.instances[2], None)
        assert judge(CLAIMS, served("hl", "paper/highlights.tex"), OWN) == Unclaimed()
        assert judge(CLAIMS, served("ext", None), OWN) == Unclaimed()

    def test_a_sibling_names_the_instance_on_this_machine(self):
        own = OwnAddresses(OWN.origins, frozenset(), (Sibling(InstanceName("paper"), origin(SIBLING_URL)),))
        assert judge(CLAIMS, served("cl", "paper/cover.tex"), own) == ClaimedOnThisMachine(
            CLAIMS.instances[2], InstanceName("paper")
        )

    def test_a_start_with_no_address_is_never_the_claimed_instance(self):
        """A hand-started server with neither --instance-url nor --public-host cannot serve a claimed document."""
        nobody = OwnAddresses(frozenset(), frozenset(), ())
        assert judge(CLAIMS, served("main", "paper/main.tex"), nobody) == ClaimedElsewhere(CLAIMS.instances[0])

    def test_what_blocks_what_is_claimable_and_what_is_served_here(self):
        judged = judge_all(
            CLAIMS,
            [
                served("main", "paper/main.tex"),
                served("rr", "paper/review.tex"),
                served("cl", "paper/cover.tex"),
                served("hl", "paper/highlights.tex"),
                served("ext", None),
            ],
            OWN,
        )
        assert [j.document.key for j in judged if blocks(j.verdict)] == ["rr", "cl"]
        assert claimable(judged) == ("paper/highlights.tex",)
        assert [j.document.key for j in judged if here(j.verdict)] == ["main"]


# ---------------------------------------------------------------- reading the repository


def repo(tmp_path: Path, claims: bytes | None = None, git_file: bool = False) -> Path:
    """A repository folder (a `.git` folder, or a `.git` file as in a worktree) with an optional claims file and a
    manuscript folder `paper` holding main.tex and review.tex."""
    root = tmp_path.resolve() / "repo"
    (root / "paper").mkdir(parents=True)
    if git_file:
        (root / ".git").write_text("gitdir: /elsewhere\n")
    else:
        (root / ".git").mkdir()
        (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    for name in ("main.tex", "review.tex"):
        (root / "paper" / name).write_text("\\documentclass{article}\n")
    if claims is not None:
        (root / ".limn").mkdir()
        (root / ".limn" / "claims.json").write_bytes(claims)
    return root


class TestReadClaims:
    """The repository root is the nearest folder holding `.git`; its `.limn/claims.json` is read without following
    links."""

    def test_root_is_found_from_a_subfolder_for_a_folder_or_a_file(self, tmp_path):
        root = repo(tmp_path)
        assert repository_root(root / "paper") == root
        worktree = repo(tmp_path / "wt", git_file=True)
        assert repository_root(worktree / "paper") == worktree

    def test_a_stray_git_entry_is_passed_over(self, tmp_path):
        """An empty .git folder (a shared /tmp can hold one) or a .git file that is not a gitdir pointer is not a
        repository: the search goes on upward, as git's does."""
        root = repo(tmp_path)
        (root / "paper" / ".git").mkdir()
        assert repository_root(root / "paper") == root
        (root / "paper" / ".git").rmdir()
        (root / "paper" / ".git").write_text("not a pointer\n")
        assert repository_root(root / "paper") == root

    @pytest.mark.skipif(os.geteuid() == 0, reason="root may enter any folder")
    def test_a_git_folder_this_account_may_not_enter_is_a_repository(self, tmp_path):
        """In another account's checkout whose .git is closed to this one, the claims are still found: they stand beside
        it, and passing over the repository would let a second instance serve a claimed document."""
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        (root / ".git").chmod(0)
        try:
            assert isinstance(read_claims(root / "paper"), ClaimsRead)
        finally:
            (root / ".git").chmod(0o755)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root may read any file")
    def test_a_git_file_this_account_may_not_read_is_a_repository(self, tmp_path):
        """A worktree or a submodule has a .git file in the folder's place; closed to this account, it is passed over no
        more than the folder is."""
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        shutil.rmtree(root / ".git")
        (root / ".git").write_text("gitdir: ../elsewhere/.git/worktrees/paper\n")
        (root / ".git").chmod(0)
        assert isinstance(read_claims(root / "paper"), ClaimsRead)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root may read any folder")
    @pytest.mark.parametrize("git_file", [False, True], ids=["clone", "worktree"])
    def test_a_repository_below_a_folder_this_account_may_only_pass_through_is_one(self, tmp_path, git_file):
        """Another account's home is often open to pass through but not to read, and no file below it can be read the
        way Limn reads one. The claims there are unusable, not absent: with a .git file, a worktree's or a submodule's,
        as with a clone's folder."""
        home = tmp_path.resolve() / "home"
        root = repo(home, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}), git_file=git_file)
        home.chmod(0o311)
        try:
            report = read_claims(root / "paper")
        finally:
            home.chmod(0o755)
        assert isinstance(report, ClaimsUnusable)
        assert report.root == root

    def test_no_repository_and_no_file_are_no_claims(self, tmp_path):
        bare = tmp_path.resolve() / "plain"
        bare.mkdir()
        if repository_root(bare) is None:  # a temp folder under a repository would find that one
            assert read_claims(bare) == NoRepository()
        root = repo(tmp_path)
        assert read_claims(root / "paper") == NoClaimsFile(root)

    def test_a_linked_claims_file_or_folder_is_unusable(self, tmp_path):
        root = repo(tmp_path)
        outside = tmp_path.resolve() / "outside"
        outside.mkdir()
        (outside / "claims.json").write_bytes(claims_bytes())
        (root / ".limn").symlink_to(outside)
        got = read_claims(root / "paper")
        assert isinstance(got, ClaimsUnusable) and "cannot be read" in got.reason

    def test_a_malformed_or_large_file_is_unusable(self, tmp_path):
        assert isinstance(read_claims(repo(tmp_path / "a", b"{") / "paper"), ClaimsUnusable)
        large = read_claims(repo(tmp_path / "b", b" " * (CLAIMS_MAX_BYTES + 1)) / "paper")
        assert isinstance(large, ClaimsUnusable) and "larger" in large.reason

    def test_a_file_is_read(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        got = read_claims(root / "paper")
        assert isinstance(got, ClaimsRead) and got.root == root


# ---------------------------------------------------------------- a server start


def docs(root: Path, *names: str) -> list[tuple[str, Path]]:
    """(key, file) documents of the manuscript folder `paper`, keyed by file stem."""
    return [(Path(n).stem, root / "paper" / n) for n in names]


def start(manuscript, documents, url, hosts, ignore, on_tailnet=True):
    """startup_claims for a command line with --instance-url url (None: absent), --ignore-claims ignore and, with
    on_tailnet, --auth tailscale."""
    return startup_claims(manuscript, documents, Namespace(instance_url=url, ignore_claims=ignore), hosts, on_tailnet)


class TestStartupClaims:
    """What a server start makes of the claims: refuse, warn, or go on."""

    def test_no_claims_file_says_nothing(self, tmp_path):
        root = repo(tmp_path)
        assert start(root / "paper", docs(root, "main.tex"), None, (), False) == ClaimsAtStart(None, (), ())

    def test_a_document_claimed_elsewhere_refuses_with_the_url_label_and_the_way_forward(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "label": "Paper", "documents": ["paper/main.tex"]}))
        got = start(root / "paper", docs(root, "main.tex"), HERE_URL, (), False)
        assert got.refusal is not None and got.status == CLAIMS_REFUSED_STATUS
        assert "paper/main.tex (main): claimed by %s (Paper)" % OTHER_URL in got.refusal
        assert str(root / ".limn" / "claims.json") in got.refusal
        assert "limn doc add" in got.refusal and "ask its owner" in got.refusal and "pull request" in got.refusal
        assert "--ignore-claims" in got.refusal

    def test_the_claimed_instance_starts_by_its_url_or_public_host(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        by_url = start(root / "paper", docs(root, "main.tex"), OTHER_URL + "viewer/", (), False)
        assert by_url.refusal is None and by_url.warnings == ()
        assert by_url.notes == (
            "claims      1 of 1 documents claimed by this instance (%s)" % (root / ".limn/claims.json"),
        )
        by_host = start(root / "paper", docs(root, "main.tex"), None, (("host.example.ts.net", 18011),), False)
        assert by_host.refusal is None
        wrong_port = start(root / "paper", docs(root, "main.tex"), None, (("host.example.ts.net", None),), False)
        assert wrong_port.refusal is not None

    def test_a_hand_started_server_without_an_address_is_refused(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        got = start(root / "paper", docs(root, "main.tex"), None, (), False)
        assert got.refusal is not None and got.status == 1  # restartable: the address may come

    def test_a_refusal_is_final_only_when_every_address_of_the_server_is_known(self, tmp_path):
        """78 (not restarted) only when the server knows every address it is served at: published on the tailnet, a
        public alias does not make up for the tailnet URL tailscale has not given yet - the claim may name it."""
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        alias = (("review.example.org", None),)
        assert start(root / "paper", docs(root, "main.tex"), None, alias, False).status == 1
        assert start(root / "paper", docs(root, "main.tex"), HERE_URL, alias, False).status == CLAIMS_REFUSED_STATUS
        behind_a_proxy = start(root / "paper", docs(root, "main.tex"), None, alias, False, on_tailnet=False)
        assert behind_a_proxy.status == CLAIMS_REFUSED_STATUS

    def test_another_instance_on_this_machine_is_named_as_such(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": SIBLING_URL, "documents": ["paper/main.tex"]}))
        got = start(root / "paper", docs(root, "main.tex"), HERE_URL, (), False)
        assert got.refusal is not None and "on this machine" in got.refusal and "--ts-port 18012" in got.refusal

    @pytest.mark.parametrize(("typed", "listed"), [("NFC", "NFD"), ("NFD", "NFC")])
    def test_a_claim_and_a_file_that_spell_one_name_two_ways_meet(self, tmp_path, typed, listed):
        """A claim written on Linux names the file macOS made, and the other way round: another instance's claim stops
        the start, this instance's lets it go on, and the document is not offered for a claim again."""
        claim = "paper/" + unicodedata.normalize(typed, "본문.tex")
        for url, stops in ((OTHER_URL, True), (HERE_URL, False)):
            root = repo(tmp_path / str(stops), claims_bytes({"url": url, "documents": [claim]}))
            name = unicodedata.normalize(listed, "본문.tex")
            (root / "paper" / name).write_text("x", encoding="utf-8")
            got = start(root / "paper", docs(root, name), HERE_URL, (), False)
            assert (got.refusal is not None) is stops, got
            assert stops or got.notes[0].startswith("claims      1 of 1 documents claimed by this instance"), got

    def test_a_claim_is_for_the_file_of_its_own_spelling_when_both_are_there(self, tmp_path):
        """Two files that differ only in how Unicode spells the name are two documents: a claim stops one of them."""
        two_spellings(tmp_path)
        names = [unicodedata.normalize(form, "본문.tex") for form in ("NFC", "NFD")]
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/" + names[0]]}))
        for name in names:
            (root / "paper" / name).write_text(ascii(name), encoding="utf-8")
        assert start(root / "paper", docs(root, names[0]), HERE_URL, (), False).refusal is not None
        assert start(root / "paper", docs(root, names[1]), HERE_URL, (), False).refusal is None

    def test_ignore_claims_warns_and_goes_on(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        got = start(root / "paper", docs(root, "main.tex", "review.tex"), HERE_URL, (), True)
        assert got.refusal is None
        assert len(got.warnings) == 1 and got.warnings[0].startswith("limn: WARNING: --ignore-claims")
        assert "paper/main.tex (main)" in got.warnings[0] and "review" not in got.warnings[0]

    def test_one_claimed_document_refuses_the_whole_start(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/review.tex"]}))
        got = start(root / "paper", docs(root, "main.tex", "review.tex"), HERE_URL, (), False)
        assert got.refusal is not None and "paper/review.tex (review)" in got.refusal

    def test_an_unusable_file_warns_and_goes_on(self, tmp_path):
        """The server may be the claimed instance: one bad commit must not take it down."""
        root = repo(tmp_path, b'{"format": "limn-claims/1", "instances": [}')
        got = start(root / "paper", docs(root, "main.tex"), HERE_URL, (), False)
        assert got.refusal is None and got.notes == ()
        assert len(got.warnings) == 1 and "cannot be used" in got.warnings[0] and "WARNING" in got.warnings[0]

    def test_a_bad_instance_url_is_refused_even_without_claims(self, tmp_path):
        root = repo(tmp_path)
        got = start(root / "paper", docs(root, "main.tex"), "https://<device>.ts.net/", (), False)
        assert got.refusal is not None and "--instance-url" in got.refusal and got.status == 1

    def test_a_document_in_a_nested_repository_is_judged_by_its_claims_from_the_superproject_too(self, tmp_path):
        """A document is its repository and its path there: a submodule (a `gitdir:` file) or a nested clone keeps its
        claims when the manuscript is the superproject."""
        for nested_git_file in (True, False):
            top = repo(tmp_path / ("file" if nested_git_file else "dir"))
            sub = top / "paper"
            if nested_git_file:
                (sub / ".git").write_text("gitdir: ../.git/modules/paper\n")
            else:
                (sub / ".git").mkdir()
                (sub / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
            (sub / ".limn").mkdir()
            (sub / ".limn" / "claims.json").write_bytes(claims_bytes({"url": OTHER_URL, "documents": ["main.tex"]}))
            for manuscript in (top, sub):
                got = start(manuscript, docs(top, "main.tex"), HERE_URL, (), False)
                assert got.refusal is not None, (nested_git_file, manuscript)
                assert "main.tex (main): claimed by %s" % OTHER_URL in got.refusal
                assert "in %s:" % (sub / ".limn" / "claims.json") in got.refusal
            assert start(top, docs(top, "main.tex"), OTHER_URL, (), False).refusal is None

    def test_documents_of_two_repositories_name_the_file_that_judged_each(self, tmp_path):
        top = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/review.tex"]}))
        sub = top / "paper" / "sub"
        sub.mkdir()
        (sub / ".git").write_text("gitdir: ../../.git/modules/sub\n")
        (sub / "main.tex").write_text("x")
        (sub / ".limn").mkdir()
        (sub / ".limn" / "claims.json").write_bytes(claims_bytes({"url": OTHER_URL, "documents": ["main.tex"]}))
        got = start(
            top / "paper", [("main", sub / "main.tex"), ("review", top / "paper/review.tex")], HERE_URL, (), False
        )
        assert got.refusal is not None and got.refusal.startswith("limn: refusing to start: 2 documents are claimed")
        assert "main.tex (main) in %s:" % (sub / ".limn/claims.json") in got.refusal
        assert "paper/review.tex (review) in %s:" % (top / ".limn/claims.json") in got.refusal
        ok = start(
            top / "paper", [("main", sub / "main.tex"), ("review", top / "paper/review.tex")], OTHER_URL, (), False
        )
        assert ok.notes == (
            "claims      2 of 2 documents claimed by this instance (%s, %s)"
            % (sub / ".limn/claims.json", top / ".limn/claims.json"),
        )

    def test_a_document_linked_from_outside_the_repository_cannot_be_claimed(self, tmp_path):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/linked.tex"]}))
        outside = tmp_path.resolve() / "elsewhere.tex"
        outside.write_text("x")
        (root / "paper" / "linked.tex").symlink_to(outside)
        got = start(root / "paper", docs(root, "linked.tex"), HERE_URL, (), False)
        assert got.refusal is None


# ---------------------------------------------------------------- the instance manager's calls


def server(*argv: str) -> list[str]:
    """Server arguments as the instance manager passes them, each after --server-arg."""
    return [a for arg in argv for a in ("--server-arg", arg)]


class TestCommand:
    """`command` (document_claims_application.main) is what instances.sh calls: check's exit status, status and
    snippet lines, over the documents the server arguments serve."""

    def args(self, root: Path, what: str, *extra: str) -> list[str]:
        return [what, *server("--manuscript", str(root / "paper"), "--doc", "main=Main:main.tex"), *extra]

    def test_check_refuses_and_ignore_claims_goes_on(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        assert command(self.args(root, "check", "--url", HERE_URL, "--action", "add 'paper'")) == 1
        assert "limn: refusing to add 'paper'" in capsys.readouterr().err
        assert command(self.args(root, "check", "--url", HERE_URL, "--ignore-claims")) == 0
        assert "WARNING: --ignore-claims" in capsys.readouterr().err

    def test_check_refuses_an_unusable_file_unless_ignored(self, tmp_path, capsys):
        root = repo(tmp_path, b"[]")
        assert command(self.args(root, "check", "--url", HERE_URL)) == 1
        assert "cannot be used" in capsys.readouterr().err
        assert command(self.args(root, "check", "--url", HERE_URL, "--ignore-claims")) == 0

    def test_check_names_a_sibling(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": SIBLING_URL, "documents": ["paper/main.tex"]}))
        assert command(self.args(root, "check", "--url", HERE_URL, "--sibling", "other=" + SIBLING_URL)) == 1
        assert "Use instance 'other' instead (limn start other)" in capsys.readouterr().err

    def test_status_lines(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "label": "P", "documents": ["paper/main.tex"]}))
        command(self.args(root, "status", "--url", HERE_URL, *server("--doc", "rr=Review:review.tex")))
        out = capsys.readouterr().out
        assert "claimed by %s (P)" % OTHER_URL in out and "rr         unclaimed" in out

    def test_entry_is_the_whole_file_without_one(self, tmp_path, capsys):
        root = repo(tmp_path)
        command(self.args(root, "entry", "--url", HERE_URL, "--label", "Paper", "--name", "paper"))
        out = capsys.readouterr().out.splitlines()
        assert out[0].startswith("--- Claim: commit this as %s" % (root / ".limn/claims.json"))
        assert json.loads("\n".join(out[1:-1])) == {
            "format": "limn-claims/1",
            "instances": [{"url": HERE_URL, "label": "Paper", "documents": ["paper/main.tex"]}],
        }

    def test_entry_says_when_every_document_is_claimed_already(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": HERE_URL, "documents": ["paper/main.tex"]}))
        command(self.args(root, "entry", "--url", HERE_URL, "--name", "paper"))
        assert "already claims every document" in capsys.readouterr().out

    def test_entry_without_a_url_or_a_repository(self, tmp_path, capsys):
        root = repo(tmp_path)
        command(self.args(root, "entry", "--name", "paper"))
        assert "no URL to claim with" in capsys.readouterr().out

    def test_hint_only_while_the_claim_is_missing(self, tmp_path, capsys):
        root = repo(tmp_path)
        command(self.args(root, "hint", "--url", HERE_URL))
        assert capsys.readouterr().out.startswith("claim   commit")
        claimed = repo(tmp_path / "b", claims_bytes({"url": HERE_URL, "documents": ["paper/main.tex"]}))
        command(self.args(claimed, "hint", "--url", HERE_URL))
        assert capsys.readouterr().out == ""

    def test_a_public_host_in_the_server_arguments_is_this_instance(self, tmp_path, capsys):
        """PUBLIC_HOSTS (as --public-host) and a --public-host in EXTRA_ARGS name this instance as they name the
        server: read by the server's own parser, in any of its spellings."""
        root = repo(tmp_path, claims_bytes({"url": PUBLIC_URL, "documents": ["paper/main.tex"]}))
        for given in (
            ["--public-host", "review.example.org"],
            ["--no-build", "--public-host=review.example.org"],
            ["--public-host", "other.example.org,review.example.org:443"],
        ):
            assert command(self.args(root, "check", "--url", HERE_URL, *server(*given))) == 0, given
        assert capsys.readouterr().err == ""
        assert command(self.args(root, "check", "--url", HERE_URL)) == 1
        command(self.args(root, "status", "--server-arg", "--public-host", "--server-arg", "review.example.org"))
        assert "main       claimed by this instance" in capsys.readouterr().out

    def test_a_doc_in_the_server_arguments_is_served_and_judged(self, tmp_path, capsys):
        """A --doc in EXTRA_ARGS reaches the server like one of DOCS, so the checks judge it too."""
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/review.tex"]}))
        assert command(self.args(root, "check", "--url", HERE_URL)) == 0
        assert command(self.args(root, "check", "--url", HERE_URL, *server("--no-build", "--doc=rr=R:review.tex"))) == 1
        assert "paper/review.tex (rr): claimed by %s" % OTHER_URL in capsys.readouterr().err

    def test_a_figure_document_awaiting_its_map_is_judged_by_the_maps_path(self, tmp_path, capsys):
        """With its build command (--doc-build) a figure document is served before its map exists - a fresh clone,
        docs/adr/0059-figure-document-builds.md D8 - so the checks judge it by the map's path below the repository;
        without the command the server would refuse the missing map and serve nothing."""
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/figs/out/figures.limnmap.json"]}))
        (root / "paper" / "figs").mkdir()
        fig = server("--doc", "fig=F:figs::out/figures.limnmap.json")
        built = server("--doc-build", "fig=figs/build.sh")
        assert command(self.args(root, "check", "--url", HERE_URL, *fig)) == 0
        assert command(self.args(root, "present", *fig)) == 1
        assert command(self.args(root, "check", "--url", HERE_URL, *fig, *built)) == 1
        assert "paper/figs/out/figures.limnmap.json (fig): claimed by %s" % OTHER_URL in capsys.readouterr().err
        assert command(self.args(root, "present", *fig, *built)) == 0
        assert command(self.args(root, "check", "--url", OTHER_URL, *fig, *built)) == 0

    def test_server_arguments_the_server_would_refuse_serve_nothing(self, tmp_path, capsys):
        """Arguments the server refuses (a bad value, --doc with --main, a missing document) start nothing, so no
        claim refuses them; status says why it read none."""
        root = repo(tmp_path, claims_bytes({"url": PUBLIC_URL, "documents": ["paper/main.tex"]}))
        for bad in (["--port", "x"], ["--main", "main.tex"], ["--doc", "x=X:missing.tex"]):
            assert command(self.args(root, "check", "--url", HERE_URL, *server(*bad))) == 0, bad
            assert command(self.args(root, "present", *server(*bad))) == 1, bad
        command(self.args(root, "status", *server("--main", "main.tex")))
        assert "claims       not read - limn run would not start: --doc and --main" in capsys.readouterr().out

    def test_an_instance_url_or_ignore_claims_in_the_server_arguments_counts(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": OTHER_URL, "documents": ["paper/main.tex"]}))
        given = ["--server-arg", "--instance-url=" + OTHER_URL]
        assert command(self.args(root, "check", "--url", HERE_URL, *given)) == 0
        assert command(self.args(root, "check", "--url", HERE_URL, "--server-arg", "--ignore-claims")) == 0
        assert "WARNING: --ignore-claims" in capsys.readouterr().err

    def test_entry_of_an_instance_reached_only_through_a_public_proxy(self, tmp_path, capsys):
        root = repo(tmp_path)
        command(self.args(root, "entry", "--name", "paper", "--server-arg", "--public-host=review.example.org"))
        out = capsys.readouterr().out.splitlines()
        assert json.loads("\n".join(out[1:-1]))["instances"][0]["url"] == PUBLIC_URL
        command(self.args(root, "hint", "--server-arg", "--public-host=review.example.org"))
        assert capsys.readouterr().out.startswith("claim   commit")

    def test_entry_extends_the_entry_that_names_any_address_of_this_instance(self, tmp_path, capsys):
        root = repo(tmp_path, claims_bytes({"url": PUBLIC_URL, "documents": ["paper/review.tex"]}))
        command(self.args(root, "entry", "--url", HERE_URL, "--server-arg", "--public-host=review.example.org"))
        assert "Add to the documents of the %s entry" % PUBLIC_URL in capsys.readouterr().out

    def test_address_is_the_url_a_claim_entry_names(self, tmp_path, capsys):
        root = repo(tmp_path)
        command(self.args(root, "address", "--url", HERE_URL, *server("--public-host=review.example.org")))
        command(self.args(root, "address", *server("--public-host=review.example.org")))
        command(self.args(root, "address"))
        assert capsys.readouterr().out == "%s\n%s\n" % (HERE_URL, PUBLIC_URL)

    def test_address_is_the_entry_the_snippet_extends(self, tmp_path, capsys):
        """With an entry already naming the second public host, snippet extends that entry, and the address it gives
        agents is that entry's URL, not the first public host."""
        root = repo(tmp_path, claims_bytes({"url": PUBLIC_URL, "documents": ["paper/review.tex"]}))
        hosts = server("--public-host", "staff.example.org,review.example.org")
        command(self.args(root, "entry", "--name", "paper", *hosts))
        assert "Add to the documents of the %s entry" % PUBLIC_URL in capsys.readouterr().out
        command(self.args(root, "address", *hosts))
        assert capsys.readouterr().out == PUBLIC_URL + "\n"

    def test_present_says_whether_any_repository_of_the_documents_has_a_claims_file(self, tmp_path, capsys):
        assert command(self.args(repo(tmp_path / "a"), "present")) == 1
        assert command(self.args(repo(tmp_path / "b", b"{"), "present")) == 0
        assert command(self.args(repo(tmp_path / "c", claims_bytes()), "present")) == 0
        capsys.readouterr()

    def test_usage_errors(self, tmp_path, capsys):
        assert command([]) == 2
        assert command(["check", "--url"]) == 2
        assert command(["check", "--manuscript", "x"]) == 2
        assert command(self.args(repo(tmp_path), "check", "--url", "ftp://x")) == 2
        capsys.readouterr()


def test_claims_flags_read_a_parsed_command_line():
    """--instance-url and --ignore-claims of a parsed command line; a hand-made one without them has neither."""
    from limn.administration.document_claims_parse import ClaimsFlags, claims_flags

    assert claims_flags(Namespace(instance_url=HERE_URL, ignore_claims=True)) == ClaimsFlags(HERE_URL, True)
    assert claims_flags(Namespace(instance_url="", ignore_claims=False)) == ClaimsFlags(None, False)
    assert claims_flags(Namespace()) == ClaimsFlags(None, False)
