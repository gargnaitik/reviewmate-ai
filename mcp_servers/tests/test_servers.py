"""Server tests against a local git repo: no network."""

import subprocess
from pathlib import Path

import pytest

from ci_results.server import log_excerpt, overall
from repo_context import repo as rc
from repo_context import server

APP = '''import os

MAX_RETRIES = 3


def load(path):
    with open(path) as f:
        return parse(f.read())


class Store:
    def get(self, key):
        return self.data[key]


def parse(text):
    return text.split(",")
'''

WEB = '''export const LIMIT = 10;
export async function fetchUser(id) {
  return db.get(id);
}
'''


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    origin = tmp_path / "origin" / "acme" / "demo.git"
    work = tmp_path / "work"
    work.mkdir()
    (work / "app.py").write_text(APP)
    (work / "web").mkdir()
    (work / "web" / "user.js").write_text(WEB)
    (work / "node_modules").mkdir()
    (work / "node_modules" / "x.js").write_text("function parse() {}\n")

    def git(*a, cwd=work):
        subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.email=t@t", "-c", "user.name=t", "add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=work, text=True).strip()
    origin.parent.mkdir(parents=True)
    git("clone", "-q", "--bare", str(work), str(origin), cwd=tmp_path)
    git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=origin)

    monkeypatch.setenv("GIT_BASE_URL", f"file://{tmp_path / 'origin'}/")
    monkeypatch.setenv("REPO_CACHE_DIR", str(tmp_path / "cache"))
    return sha


async def test_read_file_numbers_lines(git_repo):
    out = await server.read_file("acme", "demo", git_repo, "app.py", start_line=6, end_line=8)
    assert out["total_lines"] == 17
    assert out["code"].splitlines()[0] == "    6  def load(path):"


async def test_find_definitions_python_and_js(git_repo):
    defs = await server.find_definitions("acme", "demo", git_repo, "parse")
    assert [(d["path"], d["line"]) for d in defs] == [("app.py", 16)]  # node_modules skipped
    assert "return text.split" in defs[0]["code"]
    assert (await server.find_definitions("acme", "demo", git_repo, "MAX_RETRIES"))[0]["kind"] == "assignment"
    js = await server.find_definitions("acme", "demo", git_repo, "fetchUser")
    assert js[0]["path"] == "web/user.js" and "db.get" in js[0]["code"]


async def test_python_snippet_stops_at_dedent(git_repo):
    d = (await server.find_definitions("acme", "demo", git_repo, "load"))[0]
    assert "class Store" not in d["code"] and "return parse" in d["code"]


async def test_find_references(git_repo):
    refs = await server.find_references("acme", "demo", git_repo, "parse")
    assert [(r["path"], r["line"]) for r in refs] == [("app.py", 8), ("app.py", 16)]


async def test_checkout_is_cached(git_repo):
    a = await rc.checkout("acme", "demo", git_repo)
    b = await rc.checkout("acme", "demo", git_repo)
    assert a == b and (a / ".ok").exists()


@pytest.mark.parametrize("owner,repo,sha", [
    ("acme", "demo", "HEAD"),
    ("--upload-pack=evil", "demo", "a" * 40),
    ("acme", "../etc", "a" * 40),
])
async def test_rejects_bad_identifiers(owner, repo, sha):
    with pytest.raises(ValueError):
        await rc.checkout(owner, repo, sha)


async def test_path_traversal_blocked(git_repo):
    with pytest.raises(ValueError, match="outside the repository"):
        await server.read_file("acme", "demo", git_repo, "../../../../etc/passwd")
    with pytest.raises(ValueError, match="outside the repository"):
        await server.read_file("acme", "demo", git_repo, ".git/config")


async def test_symbol_must_be_identifier(git_repo):
    with pytest.raises(ValueError):
        await server.find_references("acme", "demo", git_repo, ".*")


def test_log_excerpt_keeps_failure_lines():
    log = "\n".join([f"2026-12-06T10:00:0{i}.000Z step {i}" for i in range(5)]
                    + ["2026-12-06T10:00:09.000Z FAILED tests/test_app.py::test_load - AssertionError", "done"])
    ex = log_excerpt(log)
    assert "FAILED tests/test_app.py::test_load" in ex and "2026-12-06T" not in ex
    assert "step 0" not in ex


def test_overall_state():
    assert overall([]) == "none"
    assert overall([{"status": "in_progress", "conclusion": None}]) == "pending"
    assert overall([{"status": "completed", "conclusion": "success"},
                    {"status": "completed", "conclusion": "failure"}]) == "failure"
    assert overall([{"status": "completed", "conclusion": "skipped"}]) == "success"


def test_snippet_includes_decorators(tmp_path):
    (tmp_path / "db.py").write_text(
        "import contextlib\n\n\n@contextlib.contextmanager\n@other\ndef transaction():\n    yield 1\n")
    d = rc.find_definitions(tmp_path, "transaction")[0]
    assert d["line"] == 6
    assert d["code"].splitlines()[0] == "    4  @contextlib.contextmanager"
    assert "yield 1" in d["code"]
