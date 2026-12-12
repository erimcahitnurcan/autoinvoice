"""Tests for the VIES HTTP client against a local fake server (no internet needed)."""

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from autoinvoice.validation.vies import ViesClient, ViesResult, ViesStatus, split_vat_id


@dataclass
class Reply:
    status: int = 200
    body: bytes | str | dict | list = field(default_factory=lambda: {"valid": True})
    delay: float = 0.0


class FakeVies:
    """Serves scripted replies in order (then 500s) and records every request body."""

    def __init__(self) -> None:
        self.replies: list[Reply] = []
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 (http.server naming)
                length = int(self.headers.get("Content-Length", 0))
                fake.requests.append(json.loads(self.rfile.read(length)))
                reply = fake.replies.pop(0) if fake.replies else Reply(500, "no reply left")
                time.sleep(reply.delay)
                body = reply.body
                if isinstance(body, dict | list):
                    body = json.dumps(body)
                if isinstance(body, str):
                    body = body.encode()
                try:
                    self.send_response(reply.status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # the client stopped reading (timeout or size limit)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


@pytest.fixture
def vies() -> Iterator[FakeVies]:
    fake = FakeVies()
    yield fake
    fake.close()


@pytest.fixture
def sleeps() -> list[float]:
    return []


def _client(vies: FakeVies, sleeps: list[float], **kwargs) -> ViesClient:
    return ViesClient(vies.url, sleep=sleeps.append, **kwargs)


def test_registered(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(body={"valid": True, "name": "Real Firm GmbH", "address": "x"})]

    result = _client(vies, sleeps).check("DE136695976")

    assert result.status is ViesStatus.REGISTERED
    assert result.vat_id == "DE136695976"
    assert result.checked_at.tzinfo is not None
    assert vies.requests == [{"countryCode": "DE", "vatNumber": "136695976"}]


def test_not_registered(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(body={"valid": False})]

    assert _client(vies, sleeps).check("DE136695976").status is ViesStatus.NOT_REGISTERED


def test_input_is_normalised(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(), Reply()]
    client = _client(vies, sleeps)

    client.check("de 136 695 976")
    client.check("GR123456789")

    assert vies.requests == [
        {"countryCode": "DE", "vatNumber": "136695976"},
        {"countryCode": "EL", "vatNumber": "123456789"},
    ]
    assert split_vat_id("el-123.456.789") == ("EL", "123456789")


def test_server_error_is_retried_then_unavailable(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(500, "boom")] * 3

    result = _client(vies, sleeps).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert len(vies.requests) == 3
    assert sleeps == [1.0, 3.0]


def test_retry_succeeds(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(500, "boom"), Reply(body={"valid": True})]

    assert _client(vies, sleeps).check("DE136695976").status is ViesStatus.REGISTERED
    assert len(vies.requests) == 2


def test_vies_error_body(vies: FakeVies, sleeps: list[float]) -> None:
    error = {"actionSucceed": False, "errorWrappers": [{"error": "MS_UNAVAILABLE"}]}
    vies.replies = [Reply(body=error)] * 3

    result = _client(vies, sleeps).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert "MS_UNAVAILABLE" in result.detail
    assert len(vies.requests) == 3


@pytest.mark.parametrize("body", [{}, {"valid": "true"}, "not json", []])
def test_bad_payloads(body: object, vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(body=body)] * 3

    assert _client(vies, sleeps).check("DE136695976").status is ViesStatus.UNAVAILABLE


def test_timeout(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(delay=1.0)] * 3

    started = time.perf_counter()
    result = _client(vies, sleeps, timeout=0.2).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert time.perf_counter() - started < 2.5


def test_huge_body(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(body=b"x" * (1024 * 1024))] * 3

    assert _client(vies, sleeps).check("DE136695976").status is ViesStatus.UNAVAILABLE


def test_http_400_is_not_retried(vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(400, {"actionSucceed": False, "errorWrappers": [{"error": "INVALID"}]})]

    result = _client(vies, sleeps).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert len(vies.requests) == 1
    assert sleeps == []


def test_unreachable_server_is_unavailable(sleeps: list[float]) -> None:
    client = ViesClient("http://127.0.0.1:9", sleep=sleeps.append, timeout=0.5, retries=0)

    assert client.check("DE136695976").status is ViesStatus.UNAVAILABLE


def test_result_has_no_name_or_address() -> None:
    # Data minimisation: VIES may return a real firm's name and address; never keep them.
    assert not {"name", "address"} & set(ViesResult.__slots__)


@pytest.mark.network
def test_live_test_service() -> None:
    client = ViesClient(path="/check-vat-test-service")

    assert client.check("DE100").status is ViesStatus.REGISTERED
    assert client.check("DE200").status is ViesStatus.NOT_REGISTERED


# --- review findings: the client must never raise ----------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        "[" * 30_000 + "]" * 30_000,  # deep nesting under 64 KiB: RecursionError in json
        {"actionSucceed": False, "errorWrappers": 5},  # not a list
        {"actionSucceed": False, "errorWrappers": [5, None]},
    ],
)
def test_odd_bodies_never_raise(body: object, vies: FakeVies, sleeps: list[float]) -> None:
    vies.replies = [Reply(body=body)] * 3

    assert _client(vies, sleeps).check("DE136695976").status is ViesStatus.UNAVAILABLE


def test_http_protocol_errors_never_raise(
    sleeps: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    import http.client
    import urllib.request

    def broken(*args, **kwargs):
        raise http.client.BadStatusLine("garbage")

    monkeypatch.setattr(urllib.request, "urlopen", broken)

    result = ViesClient(sleep=sleeps.append).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert "BadStatusLine" in result.detail


@pytest.mark.parametrize("user_error", ["MS_UNAVAILABLE", "TIMEOUT", "SERVICE_UNAVAILABLE"])
def test_user_error_outage_is_not_a_negative_answer(
    user_error: str, vies: FakeVies, sleeps: list[float]
) -> None:
    # VIES may say valid=false while it actually means "member state not reachable".
    vies.replies = [Reply(body={"valid": False, "userError": user_error})] * 3

    result = _client(vies, sleeps).check("DE136695976")

    assert result.status is ViesStatus.UNAVAILABLE
    assert user_error in result.detail


@pytest.mark.parametrize(("user_error", "valid"), [("VALID", True), ("INVALID", False)])
def test_user_error_answers_are_kept(
    user_error: str, valid: bool, vies: FakeVies, sleeps: list[float]
) -> None:
    vies.replies = [Reply(body={"valid": valid, "userError": user_error})]

    status = _client(vies, sleeps).check("DE136695976").status

    assert status is (ViesStatus.REGISTERED if valid else ViesStatus.NOT_REGISTERED)
