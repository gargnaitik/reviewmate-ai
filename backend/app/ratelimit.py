"""Rate limits for the public API. Every review costs several LLM calls on a free Groq
quota, so an unauthenticated endpoint needs a ceiling:

* per client IP: a sliding window (default 5 reviews / 10 min), stops one person
  or script from hogging the service;
* global per day (default 100), so even many IPs can't drain the quota.

In-memory on purpose: one instance, no extra infrastructure. With several
instances this would move to Redis (same logic, shared counters).
"""

import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request


def client_ip(request: Request) -> str:
    """Render (like most proxies) appends the real client IP as the *last*
    X-Forwarded-For entry. Earlier entries are whatever the client sent, so
    trusting the first one would let anyone dodge the limit by faking it."""
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


class RateLimiter:
    def __init__(self, per_ip: int, window_s: int, per_day: int, clock=time.monotonic, what: str = "reviews") -> None:
        self.per_ip, self.window_s, self.per_day, self.clock, self.what = per_ip, window_s, per_day, clock, what
        self.hits: dict[str, deque[float]] = defaultdict(deque)
        self.day: tuple[int, int] = (0, 0)  # (day number, count)

    def check_day(self) -> None:
        """Only the global daily cap: for the authenticated GitHub Action, whose
        requests all come from GitHub's runners, so a per-IP window makes no sense."""
        today = int(time.time() // 86400)
        day, count = self.day if self.day[0] == today else (today, 0)
        if count >= self.per_day:
            raise HTTPException(429, f"This demo's daily limit for {self.what} is used up; try again tomorrow.",
                                headers={"Retry-After": "3600"})
        self.day = (day, count + 1)

    def check(self, ip: str) -> None:
        now = self.clock()
        q = self.hits[ip]
        while q and now - q[0] >= self.window_s:
            q.popleft()
        if len(q) >= self.per_ip:
            retry = int(self.window_s - (now - q[0])) + 1
            raise HTTPException(429, f"Too many {self.what} from you; try again in {retry}s.",
                                headers={"Retry-After": str(retry)})
        today = int(time.time() // 86400)
        day, count = self.day if self.day[0] == today else (today, 0)
        if count >= self.per_day:
            raise HTTPException(429, f"This demo's daily limit for {self.what} is used up; try again tomorrow.",
                                headers={"Retry-After": "3600"})
        q.append(now)
        self.day = (day, count + 1)
        if len(self.hits) > 10_000:  # forget idle IPs so memory stays bounded
            self.hits = defaultdict(deque, {k: v for k, v in self.hits.items() if v and now - v[-1] < self.window_s})
