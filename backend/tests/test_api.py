"""POST /reviews/auto: the endpoint the GitHub Action calls."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from app import main
from app.config import get_settings
from app.ratelimit import RateLimiter

PR = "https://github.com/acme/web/pull/7"
SHA = "a" * 40


class StubGraph:
    """Stands in for the compiled graph: runs never finish, state starts empty."""

    def __init__(self):
        self.started: list[str] = []
        self.hold = asyncio.Event()

    async def ainvoke(self, inp, config):
        self.started.append(config["configurable"]["thread_id"])
        await self.hold.wait()

    async def aget_state(self, config):
        return SimpleNamespace(values={}, next=(), interrupts=())


@pytest.fixture
async def client(monkeypatch):
    monkeypatch.setattr(get_settings(), "action_token", "s3cret")
    monkeypatch.setattr(get_settings(), "allowed_repos", "acme/web")
    graph = StubGraph()
    main.app.state.graph = graph
    main.app.state.runner = main.Runner()
    main.app.state.limiter = RateLimiter(per_ip=5, window_s=600, per_day=2)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://t") as c:
        yield c, graph
    graph.hold.set()
    await asyncio.sleep(0)


def post(c, token="s3cret", **body):
    return c.post("/reviews/auto", json={"pr_url": PR, "head_sha": SHA, **body},
                  headers={"Authorization": f"Bearer {token}"} if token else {})


async def test_auto_review_needs_the_token(client):
    c, graph = client
    assert (await post(c, token=None)).status_code == 401
    assert (await post(c, token="wrong")).status_code == 401
    assert graph.started == []


async def test_auto_review_is_off_without_a_configured_token(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr(get_settings(), "action_token", "")
    assert (await post(c, token="")).status_code == 503  # an empty secret must never authenticate


async def test_auto_review_refuses_repos_outside_the_allowlist(client):
    c, graph = client
    r = await c.post("/reviews/auto", json={"pr_url": "https://github.com/evil/x/pull/1", "head_sha": SHA},
                     headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 403 and graph.started == []


async def test_one_review_per_commit(client):
    c, graph = client
    first = await post(c)
    again = await post(c)  # a re-run of the Action for the same commit
    assert first.status_code == 202 and again.status_code == 200
    assert first.json()["id"] == again.json()["id"] == main.auto_review_id("acme", "web", 7, SHA)
    await asyncio.sleep(0)  # let the background run start
    assert len(graph.started) == 1

    newer = await post(c, head_sha="b" * 40)  # a new push gets a new review
    assert newer.status_code == 202 and newer.json()["id"] != first.json()["id"]
    await asyncio.sleep(0)
    assert len(graph.started) == 2


async def test_auto_review_counts_against_the_daily_cap(client):
    c, _ = client
    assert (await post(c, head_sha="1" * 40)).status_code == 202
    assert (await post(c, head_sha="2" * 40)).status_code == 202
    assert (await post(c, head_sha="3" * 40)).status_code == 429  # per_day=2


async def test_rejects_malformed_sha(client):
    c, _ = client
    assert (await post(c, head_sha="not-a-sha")).status_code == 422
