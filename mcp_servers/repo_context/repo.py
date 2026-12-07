"""Shallow checkouts of a PR's head commit, plus code search over them.

Pure Python search (no ripgrep binary): demo repos are small, and it keeps the
container to git + Python. Every input that reaches git or the filesystem is
validated first: owner/repo/sha by strict regex, paths resolved and kept inside
the checkout, so a tool call can't read outside the repo or inject git options.
"""

import asyncio
import base64
import os
import re
import shutil
import time
from pathlib import Path

OWNER_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
SYMBOL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

SKIP_DIRS = {".git", "node_modules", "dist", "build", "vendor", ".venv", "venv", "__pycache__", ".next", ".tox"}
CODE_EXT = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".go", ".java", ".kt", ".rb", ".rs", ".php",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".swift", ".scala", ".sql", ".sh",
}
MAX_FILE_BYTES = 500_000
MAX_CHECKOUTS = 20

_locks: dict[str, asyncio.Lock] = {}


def cache_dir() -> Path:
    return Path(os.getenv("REPO_CACHE_DIR", "/tmp/reviewmate-repos"))


def validate(owner: str, repo: str, sha: str) -> None:
    if not (OWNER_REPO.match(owner) and OWNER_REPO.match(repo)):
        raise ValueError("invalid owner or repo name")
    if not SHA.match(sha):
        raise ValueError("sha must be a full 40-character lowercase commit sha")


async def _git(*args: str, cwd: Path, timeout: float = 90) -> None:
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        raise RuntimeError(f"git {args[0]} timed out") from None
    if proc.returncode != 0:
        raise RuntimeError(f"git {args[0]} failed: {err.decode(errors='replace')[-300:]}")


def _evict() -> None:
    dirs = sorted((d for d in cache_dir().iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime)
    for d in dirs[:-MAX_CHECKOUTS]:
        shutil.rmtree(d, ignore_errors=True)


async def checkout(owner: str, repo: str, sha: str) -> Path:
    """Fetch exactly one commit (depth 1) into the cache; reuse it next time."""
    validate(owner, repo, sha)
    dest = cache_dir() / f"{owner}__{repo}__{sha}"
    lock = _locks.setdefault(str(dest), asyncio.Lock())
    async with lock:
        if (dest / ".ok").exists():
            os.utime(dest)  # mark recently used for eviction
            return dest
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True)
        base = os.getenv("GIT_BASE_URL", "https://github.com/")
        url = f"{base}{owner}/{repo}.git"
        auth: list[str] = []
        if (token := os.getenv("GITHUB_TOKEN")) and url.startswith("https://github.com/"):
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            auth = ["-c", f"http.extraheader=AUTHORIZATION: basic {basic}"]  # never written to disk
        try:
            await _git("init", "-q", cwd=dest)
            await _git(*auth, "fetch", "-q", "--depth", "1", url, sha, cwd=dest)
            await _git("-c", "advice.detachedHead=false", "checkout", "-q", "FETCH_HEAD", cwd=dest)
        except Exception:
            shutil.rmtree(dest, ignore_errors=True)
            raise
        (dest / ".ok").write_text(str(time.time()))
        _evict()
        return dest


def safe_path(root: Path, path: str) -> Path:
    p = (root / path).resolve()
    if not p.is_relative_to(root.resolve()) or ".git" in p.relative_to(root.resolve()).parts:
        raise ValueError(f"path outside the repository: {path!r}")
    return p


def code_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.suffix.lower() in CODE_EXT and p.stat().st_size <= MAX_FILE_BYTES:
                yield p


def read_lines(p: Path) -> list[str]:
    return p.read_text(encoding="utf-8", errors="replace").splitlines()


def number(lines: list[str], start: int) -> str:
    return "\n".join(f"{start + i:>5}  {line}" for i, line in enumerate(lines))


def definition_patterns(symbol: str) -> list[tuple[str, re.Pattern]]:
    s = re.escape(symbol)
    return [
        ("python function", re.compile(rf"^\s*(async\s+)?def\s+{s}\s*\(")),
        ("class", re.compile(rf"^\s*(export\s+)?(default\s+)?(abstract\s+)?(class|interface|struct|enum|type)\s+{s}\b")),
        ("function", re.compile(rf"^\s*(export\s+)?(default\s+)?(async\s+)?function\*?\s+{s}\s*[(<]")),
        ("variable", re.compile(rf"^\s*(export\s+)?(const|let|var)\s+{s}\s*[:=]")),
        ("go function", re.compile(rf"^\s*func\s+(\([^)]*\)\s*)?{s}\s*[(\[]")),
        ("assignment", re.compile(rf"^{s}\s*(:\s*[^=]+)?=[^=]")),  # module-level constant
    ]


def decorator_start(lines: list[str], i: int, limit: int = 10) -> int:
    """First line of the decorators / annotations stacked directly above line i.
    They change what a definition does (@contextmanager, @property, @cache), so
    a snippet without them misleads the model."""
    start = i
    while start > 0 and i - start < limit and lines[start - 1].lstrip().startswith("@"):
        start -= 1
    return start


def snippet_end(lines: list[str], i: int, max_lines: int) -> int:
    """Where a definition starting at line i ends: for indented languages, the
    first non-blank line indented no deeper than the definition; else max_lines."""
    indent = len(lines[i]) - len(lines[i].lstrip())
    end = i + 1
    while end < len(lines) and end - i < max_lines:
        line = lines[end]
        if line.strip() and len(line) - len(line.lstrip()) <= indent and not line.lstrip().startswith((")", "]", "}")):
            break
        end += 1
    return end


def find_definitions(root: Path, symbol: str, max_results: int = 5, max_lines: int = 40) -> list[dict]:
    if not SYMBOL.match(symbol):
        raise ValueError("symbol must be a plain identifier")
    patterns = definition_patterns(symbol)
    out: list[dict] = []
    for p in code_files(root):
        lines = read_lines(p)
        for i, line in enumerate(lines):
            for kind, pat in patterns:
                if pat.search(line):
                    start = decorator_start(lines, i)
                    end = snippet_end(lines, i, max_lines)
                    out.append({"path": str(p.relative_to(root)), "line": i + 1, "kind": kind,
                                "code": number(lines[start:end], start + 1)})
                    break
            if len(out) >= max_results:
                return out
    return out


def find_references(root: Path, symbol: str, max_results: int = 20) -> list[dict]:
    if not SYMBOL.match(symbol):
        raise ValueError("symbol must be a plain identifier")
    word = re.compile(rf"\b{re.escape(symbol)}\b")
    out: list[dict] = []
    for p in code_files(root):
        for i, line in enumerate(read_lines(p)):
            if word.search(line):
                out.append({"path": str(p.relative_to(root)), "line": i + 1, "text": line.strip()[:200]})
                if len(out) >= max_results:
                    return out
    return out
