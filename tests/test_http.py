"""Tests for retries, backoff and pacing in the HTTP client."""

from __future__ import annotations

import pytest
import requests
import responses

URL = "https://api.energy-charts.info/price"


@responses.activate
def test_retry_after_header_is_honoured(client, clock) -> None:
    responses.get(URL, status=429, headers={"Retry-After": "17"})
    responses.get(URL, json={"ok": True})
    assert client.get(URL).json() == {"ok": True}
    assert 17 in clock.sleeps


@responses.activate
def test_server_errors_back_off_exponentially(client, clock, cfg) -> None:
    for _ in range(3):
        responses.get(URL, status=503)
    responses.get(URL, json={})
    client.get(URL)
    base = cfg.http.backoff_base_seconds
    backoffs = [s for s in clock.sleeps if s in (base, base * 2, base * 4)]
    assert backoffs == [base, base * 2, base * 4]


@responses.activate
def test_not_found_is_not_retried(client) -> None:
    responses.get(URL, status=404)
    with pytest.raises(requests.HTTPError):
        client.get(URL)
    assert len(responses.calls) == 1


@responses.activate
def test_gives_up_after_max_retries(client, cfg) -> None:
    responses.get(URL, status=503)
    with pytest.raises(requests.HTTPError):
        client.get(URL)
    assert len(responses.calls) == cfg.http.max_retries + 1


@responses.activate
def test_timeouts_are_retried(client) -> None:
    responses.get(URL, body=requests.Timeout("read timed out"))
    responses.get(URL, json={"ok": True})
    assert client.get(URL).json() == {"ok": True}


@responses.activate
def test_requests_are_spaced_by_min_interval(client, clock, cfg) -> None:
    responses.get(URL, json={})
    client.get(URL)
    client.get(URL)
    assert clock.sleeps == [cfg.http.min_interval_seconds]
