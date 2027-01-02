"""GitHub on this machine: its API over repositories made by git in a folder, and those repositories for git itself."""

import contextlib
import json
import os
import subprocess
import threading
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

TOKEN = "github_pat_ThisIsTheSecretOfExample"
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Alice",
    "GIT_AUTHOR_EMAIL": "alice@example.com",
    "GIT_COMMITTER_NAME": "Alice",
    "GIT_COMMITTER_EMAIL": "alice@example.com",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(folder: Path, *args: str) -> str:
    """What git prints."""
    return subprocess.run(
        ["git", *args], cwd=folder, env=ENV, check=True, capture_output=True, text=True, timeout=30
    ).stdout


class FakeGithub:
    """The repositories by their number. token is the one it takes; down makes every answer an error."""

    def __init__(self, folder: Path) -> None:
        """No repository yet."""
        self.folder = folder
        self.numbers: dict[int, str] = {}
        self.sizes: dict[int, int] = {}
        self.branches: dict[int, str] = {}
        self.token = TOKEN
        self.down: int | None = None
        self.asked: list[str] = []
        outer = self

        class Api(BaseHTTPRequestHandler):
            """One question."""

            def log_message(self, *_args: object) -> None:
                """Say nothing."""

            def do_GET(self) -> None:
                """Answer it."""
                outer.asked.append(self.path)
                status, body = outer.answer(self.path, self.headers.get("Authorization"), self.headers.get("Accept"))
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api = "http://127.0.0.1:%d" % self.server.server_port
        self.origin = "file://%s/" % folder

    def make(self, number: int, name: str, files: Mapping[str, str], branch: str = "main") -> Path:
        """A repository with one commit; the folder a person would work in."""
        work, bare = self.folder / "work" / name, self.folder / (name + ".git")
        work.mkdir(parents=True)
        git(work, "init", "-q", "-b", branch)
        self.commit(work, files)
        bare.parent.mkdir(parents=True, exist_ok=True)
        git(self.folder, "clone", "-q", "--bare", str(work), str(bare))
        git(work, "remote", "add", "origin", str(bare))
        self.numbers[number] = name
        self.branches[number] = branch
        return work

    def commit(self, work: Path, files: Mapping[str, str], push: bool = False) -> None:
        """Commit these files."""
        for path, text in files.items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_text(text)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "a change")
        if push:
            git(work, "push", "-q", "--force", "origin", "HEAD")

    def rename(self, number: int, name: str) -> None:
        """Give a repository another name."""
        old, new = self.folder / (self.numbers[number] + ".git"), self.folder / (name + ".git")
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)
        self.numbers[number] = name

    def described(self, number: int) -> dict[str, object]:
        """A repository as the API says it."""
        name = self.numbers[number]
        return {
            "id": number,
            "full_name": name,
            "default_branch": self.branches[number],
            "pushed_at": "2027-01-01T00:00:00Z",
            "private": True,
            "size": self.sizes.get(number, 10),
        }

    def answer(self, path: str, token: str | None, accept: str | None) -> tuple[int, bytes]:
        """Status and body."""
        if self.down is not None:
            return self.down, b"{}"
        if token != "Bearer " + self.token:
            return 401, b"{}"
        if path.startswith("/user/repos"):
            return 200, json.dumps(
                [self.described(number) for number in self.numbers] if "&page=1&" in path else []
            ).encode()
        if path.startswith("/repositories/"):
            number = int(path.rpartition("/")[2])
            return (200, json.dumps(self.described(number)).encode()) if number in self.numbers else (404, b"{}")
        name, _, rest = path.removeprefix("/repos/").partition("/git/")
        owner, called, *more = name.split("/", 3)
        name, more = owner + "/" + called.partition("?")[0], [unquote(part) for part in more]
        number = next((n for n, held in self.numbers.items() if held.lower() == name.lower()), None)
        if number is None:
            return 404, b"{}"
        bare = self.folder / (self.numbers[number] + ".git")
        if not bare.is_dir():
            return 404, b"{}"
        if not rest and not more:
            return 200, json.dumps(self.described(number)).encode()
        if not rest:
            there = git(bare, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split()
            if len(more) == 1:
                return 200, json.dumps([{"name": one} for one in there] if "&page=1" in path else []).encode()
            return (200, b"{}") if more[1] in there else (404, b"{}")
        if rest.startswith("trees/"):
            at = "refs/heads/" + unquote(rest.removeprefix("trees/").partition("?")[0])
            lines = git(bare, "ls-tree", "-r", "-l", at).splitlines()
            tree = []
            for line in lines:
                about, _, file = line.partition("\t")
                mode, kind, sha, size = about.split()
                tree.append({"path": file, "mode": mode, "type": kind, "sha": sha, "size": int(size)})
            return 200, json.dumps({"tree": tree, "truncated": False}).encode()
        assert accept == "application/vnd.github.raw+json"
        return 200, git(bare, "cat-file", "blob", rest.rpartition("/")[2]).encode()


@contextlib.contextmanager
def fake_github(folder: Path) -> Iterator[FakeGithub]:
    """A GitHub that is ended at the end."""
    folder.mkdir()
    made = FakeGithub(folder)
    try:
        yield made
    finally:
        made.server.shutdown()
        made.server.server_close()
