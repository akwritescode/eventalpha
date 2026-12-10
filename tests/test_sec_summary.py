import asyncio
import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from eventalpha.sec.summary import MAX_INPUT_CHARS, TransientSummaryError, summarize_filing

DISCLOSURE = "The parties terminated the merger agreement."


class FakeMessages:
    def __init__(self, respond):
        self.respond = respond
        self.requests: list[dict] = []

    async def create(self, **request):
        self.requests.append(request)
        return self.respond(request)


def client(respond) -> SimpleNamespace:
    return SimpleNamespace(messages=FakeMessages(respond))


def answer(output: dict, stop_reason: str = "end_turn"):
    def respond(_request):
        return SimpleNamespace(stop_reason=stop_reason, content=[SimpleNamespace(type="text", text=json.dumps(output))])

    return respond


def run(fake, body: str):
    return asyncio.run(summarize_filing(fake, "test-model", "Form 8-K", body))


@pytest.mark.parametrize("quote", [DISCLOSURE, "The parties completed the merger."])
def test_summary_requires_a_quote_from_the_filing(quote):
    body = ("Cover page boilerplate.\n" * 300) + DISCLOSURE
    fake = client(
        answer({"summary": "The parties called off their merger.", "quote": quote, "material_disclosure": True})
    )
    if quote == DISCLOSURE:
        assert run(fake, body) == ("The parties called off their merger.", True)
    else:
        with pytest.raises(ValueError, match="supporting quote"):
            run(fake, body)
    request = fake.messages.requests[0]
    assert request["messages"][0]["content"] == f"Form 8-K\n\n{body}"
    assert request["output_config"]["format"]["type"] == "json_schema"


def test_long_filings_are_capped_and_the_quote_must_come_from_the_sent_text():
    body = "x" * MAX_INPUT_CHARS + " " + DISCLOSURE
    fake = client(answer({"summary": "Merger ended.", "quote": DISCLOSURE, "material_disclosure": True}))
    with pytest.raises(ValueError, match="supporting quote"):
        run(fake, body)
    assert len(fake.messages.requests[0]["messages"][0]["content"]) == len("Form 8-K\n\n") + MAX_INPUT_CHARS


def test_nothing_substantive_is_a_result_not_a_failure():
    fake = client(answer({"summary": "", "quote": "", "material_disclosure": False}))
    assert run(fake, "Cover page only.") == (None, False)


def test_incomplete_or_invalid_answers_count_as_failures():
    with pytest.raises(ValueError, match="incomplete"):
        run(client(answer({}, stop_reason="max_tokens")), DISCLOSURE)
    with pytest.raises(ValueError, match="valid JSON"):
        run(client(answer({"summary": "x"})), DISCLOSURE)


def status_error(status: int):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, request=request)
    return anthropic.APIStatusError("error", response=response, body=None)


@pytest.mark.parametrize(
    "error",
    [
        status_error(429),
        status_error(529),
        anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com")),
    ],
)
def test_rate_limits_overload_and_network_errors_are_transient(error):
    def fail(_request):
        raise error

    with pytest.raises(TransientSummaryError):
        run(client(fail), DISCLOSURE)


def test_a_rejected_request_is_a_failure_not_transient():
    def fail(_request):
        raise status_error(400)

    with pytest.raises(ValueError, match="HTTP 400"):
        run(client(fail), DISCLOSURE)
