import json
from unittest.mock import Mock

import pytest

from travel_form.ollama import OllamaClient, OllamaError
from travel_form.schemas import EmailFacts


def response_connection(monkeypatch, body, status=200):
    connection = Mock()
    connection.getresponse.return_value.status = status
    connection.getresponse.return_value.read.return_value = body
    monkeypatch.setattr("travel_form.ollama.HTTPConnection", lambda *_args, **_kwargs: connection)
    return connection


@pytest.mark.parametrize(("body", "message"), [
    (b"not JSON", "malformed"),
    (b'{"message":{}}', "malformed"),
    (b'{"done":true,"message":{"content":"not JSON"}}', "schema validation"),
    (b'{"done":true,"message":{"content":"{}"}}', "schema validation"),
    (b'{"done":true,"done_reason":"length","message":{"content":"{}"}}', "incomplete"),
])
def test_bad_responses(monkeypatch, body, message):
    response_connection(monkeypatch, body)
    with pytest.raises(OllamaError, match=message):
        OllamaClient().extract("system", "email", EmailFacts)


def test_missing_model(monkeypatch):
    response_connection(monkeypatch, b"{}", status=404)
    with pytest.raises(OllamaError, match="ollama pull gemma3:4b"):
        OllamaClient().extract("system", "email", EmailFacts)


def test_connection_error(monkeypatch):
    connection = response_connection(monkeypatch, b"")
    connection.request.side_effect = ConnectionRefusedError
    with pytest.raises(OllamaError, match="local Ollama"):
        OllamaClient().extract("system", "email", EmailFacts)
    connection.close.assert_called_once()


def test_structured_request(monkeypatch):
    body = json.dumps({
        "done": True,
        "message": {"content": '{"booking_type":"unrelated","status":"not_applicable"}'},
    }).encode()
    connection = response_connection(monkeypatch, body)
    facts = OllamaClient().extract("system", "email", EmailFacts)
    method, path, payload = connection.request.call_args.args
    payload = json.loads(payload)
    assert (method, path) == ("POST", "/api/chat")
    assert payload["model"] == "gemma3:4b"
    assert payload["options"]["temperature"] == 0
    assert payload["format"] == EmailFacts.model_json_schema()
    assert facts.booking_type.value == "unrelated"
