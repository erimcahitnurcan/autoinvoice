"""Tests for the caching VIES checker (cache, 24 h expiry, cool-down after outages)."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from autoinvoice.storage import InvoiceDatabase
from autoinvoice.validation.vies import CachedViesChecker, ViesResult, ViesStatus, split_vat_id

T0 = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class CountingClient:
    """Answers with a fixed status and counts the calls (stands in for ViesClient)."""

    def __init__(self, clock: Clock, status: ViesStatus = ViesStatus.REGISTERED) -> None:
        self.clock = clock
        self.status = status
        self.calls: list[str] = []

    def check(self, vat_id: str) -> ViesResult:
        self.calls.append(vat_id)
        country, number = split_vat_id(vat_id)
        return ViesResult(country + number, self.status, self.clock())


class MemoryCache:
    def __init__(self) -> None:
        self.rows: dict[str, tuple[bool, datetime]] = {}

    def get_vies_check(self, vat_id: str) -> tuple[bool, datetime] | None:
        return self.rows.get(vat_id)

    def save_vies_check(self, vat_id: str, registered: bool, checked_at: datetime) -> None:
        self.rows[vat_id] = (registered, checked_at)


def _checker(status: ViesStatus = ViesStatus.REGISTERED):
    clock = Clock()
    client = CountingClient(clock, status)
    cache = MemoryCache()
    return CachedViesChecker(client, cache, now=clock), client, cache, clock


def test_definite_answers_are_cached() -> None:
    checker, client, cache, clock = _checker(ViesStatus.NOT_REGISTERED)

    first = checker.check("DE136695976")
    clock.advance(hours=1)
    second = checker.check("DE136695976")

    assert len(client.calls) == 1
    assert first.status is second.status is ViesStatus.NOT_REGISTERED
    assert second.checked_at == T0  # the date of the real answer, not of the cache hit
    assert cache.rows == {"DE136695976": (False, T0)}


def test_cache_key_is_normalised() -> None:
    checker, client, _, _ = _checker()

    checker.check("de136695976")
    result = checker.check("DE 136 695 976")

    assert len(client.calls) == 1
    assert result.vat_id == "DE136695976"


def test_unavailable_is_not_cached() -> None:
    checker, client, cache, clock = _checker(ViesStatus.UNAVAILABLE)

    checker.check("DE136695976")
    clock.advance(minutes=5)  # past the cool-down
    checker.check("DE136695976")

    assert len(client.calls) == 2
    assert cache.rows == {}


def test_stale_at_exactly_24h() -> None:
    checker, client, _, clock = _checker()

    checker.check("DE136695976")
    clock.advance(hours=24)
    checker.check("DE136695976")

    assert len(client.calls) == 2


def test_cooldown_skips_calls_for_60s_after_unavailable() -> None:
    checker, client, _, clock = _checker(ViesStatus.UNAVAILABLE)

    checker.check("DE136695976")
    clock.advance(seconds=30)
    skipped = checker.check("DE123456788")  # another ID: VIES itself is down
    clock.advance(seconds=31)
    checker.check("DE123456788")

    assert client.calls == ["DE136695976", "DE123456788"]
    assert skipped.status is ViesStatus.UNAVAILABLE
    assert "cool-down" in skipped.detail


def test_cache_hit_is_served_during_cooldown() -> None:
    checker, client, _, clock = _checker()
    checker.check("DE136695976")  # cached as registered
    client.status = ViesStatus.UNAVAILABLE
    checker.check("DE123456788")  # outage starts

    result = checker.check("DE136695976")

    assert result.status is ViesStatus.REGISTERED
    assert len(client.calls) == 2


def test_works_with_the_real_database(tmp_path: Path) -> None:
    clock = Clock()
    client = CountingClient(clock)
    with InvoiceDatabase(tmp_path / "v.db") as db:
        CachedViesChecker(client, db, now=clock).check("DE136695976")
        again = CachedViesChecker(client, db, now=clock).check("DE136695976")

    assert len(client.calls) == 1
    assert again.status is ViesStatus.REGISTERED


def test_cooldown_starts_when_the_failed_call_ends() -> None:
    # Review finding: a full outage takes ~34 s (timeouts and backoff); the 60 s of
    # quiet must count from the end of that call, not from its start.
    clock = Clock()

    class SlowDown(CountingClient):
        def check(self, vat_id: str) -> ViesResult:
            self.clock.advance(seconds=34)
            return super().check(vat_id)

    client = SlowDown(clock, ViesStatus.UNAVAILABLE)
    checker = CachedViesChecker(client, MemoryCache(), now=clock)

    checker.check("DE136695976")  # ends at T0 + 34 s
    clock.advance(seconds=40)  # T0 + 74 s: only 40 s after the failure
    checker.check("DE123456788")

    assert client.calls == ["DE136695976"]
