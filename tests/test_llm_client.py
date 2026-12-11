"""Tests for the model client (src/llm/client.py): cache and retries. No API calls are made:
send_once, the only function that would reach the network, is replaced by a fake."""

import groq
import httpx
import pytest

from src import config
from src.llm import client

ANSWER_FORMAT = {"type": "json_object"}
REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def fake_reply(text='{"explanation": "x", "suggested_action": "confirm_match"}'):
    return {"text": text, "prompt_tokens": 100, "completion_tokens": 20}


@pytest.fixture(autouse=True)
def no_network_and_temp_cache(tmp_path, monkeypatch):
    """Every test gets an empty cache folder, no real waiting, and no real send."""
    monkeypatch.setattr(config, "LLM_CACHE_DIR", tmp_path / "llm_cache")
    monkeypatch.setattr(client.time, "sleep", lambda seconds: None)

    def must_not_send(*args):
        raise AssertionError("a test tried to reach the real API")
    monkeypatch.setattr(client, "send_once", must_not_send)


def test_second_call_with_same_prompt_comes_from_the_cache(monkeypatch):
    sent = []
    monkeypatch.setattr(client, "send_once", lambda *args: sent.append(args) or fake_reply())

    first = client.call_model("system", "packet A", ANSWER_FORMAT)
    second = client.call_model("system", "packet A", ANSWER_FORMAT)

    assert len(sent) == 1                      # the API was asked once
    assert first["from_cache"] is False and second["from_cache"] is True
    assert second["text"] == first["text"]
    assert second["prompt_tokens"] == 100      # the original request's tokens are kept


def test_a_different_prompt_is_not_answered_from_the_cache(monkeypatch):
    sent = []
    monkeypatch.setattr(client, "send_once", lambda *args: sent.append(args) or fake_reply())
    client.call_model("system", "packet A", ANSWER_FORMAT)
    client.call_model("system", "packet B", ANSWER_FORMAT)
    assert len(sent) == 2


def test_network_error_is_retried(monkeypatch):
    outcomes = [groq.APIConnectionError(request=REQUEST), fake_reply()]

    def flaky_send(*args):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    monkeypatch.setattr(client, "send_once", flaky_send)

    reply = client.call_model("system", "packet A", ANSWER_FORMAT)
    assert reply["attempts"] == 2
    assert reply["from_cache"] is False


def test_gives_up_after_the_last_attempt_and_caches_nothing(monkeypatch):
    def always_down(*args):
        raise groq.APIConnectionError(request=REQUEST)
    monkeypatch.setattr(client, "send_once", always_down)

    with pytest.raises(client.ModelUnavailable) as failure:
        client.call_model("system", "packet A", ANSWER_FORMAT)
    assert failure.value.attempts == config.LLM_MAX_ATTEMPTS   # every failed request is counted
    assert not config.LLM_CACHE_DIR.exists()


def test_long_rate_limit_wait_means_stop_not_sleep(monkeypatch):
    # A daily limit asks us to wait far longer than LLM_MAX_WAIT_SECONDS: stop at once.
    response = httpx.Response(429, request=REQUEST, headers={"retry-after": "3600"})
    tries = []

    def rate_limited(*args):
        tries.append(1)
        raise groq.RateLimitError("limit reached", response=response, body=None)
    monkeypatch.setattr(client, "send_once", rate_limited)

    with pytest.raises(client.ModelUnavailable):
        client.call_model("system", "packet A", ANSWER_FORMAT)
    assert len(tries) == 1


def test_refused_prompt_gives_empty_reply_that_is_not_cached(monkeypatch):
    response = httpx.Response(400, request=REQUEST)

    def refused(*args):
        raise groq.BadRequestError("bad json", response=response, body=None)
    monkeypatch.setattr(client, "send_once", refused)

    reply = client.call_model("system", "packet A", ANSWER_FORMAT)
    assert reply["text"] == ""
    assert not config.LLM_CACHE_DIR.exists()
