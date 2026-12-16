from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from travel_form import gemini
from travel_form.model_client import ModelError
from travel_form.schemas import BookingRelevance


def test_gemini_requires_a_key(monkeypatch):
    monkeypatch.setattr(gemini, "load_dotenv", lambda _: None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ModelError, match="GEMINI_API_KEY"):
        gemini.GeminiClient()


@pytest.mark.parametrize("content", ['{"has_specific_booking":true}', '{"has_specific_booking":"true"}'])
def test_gemini_requests_and_validates_the_output_schema(monkeypatch, content):
    monkeypatch.setattr(gemini, "load_dotenv", lambda _: None)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    factory = Mock()
    monkeypatch.setattr(gemini, "OpenAI", factory)
    create = factory.return_value.chat.completions.create
    create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop", message=SimpleNamespace(content=content),
    )])
    client = gemini.GeminiClient()

    if content == '{"has_specific_booking":true}':
        assert client.extract("Classify the booking", "Test email", BookingRelevance).has_specific_booking
    else:
        with pytest.raises(ModelError, match="failed schema validation at has_specific_booking"):
            client.extract("Classify the booking", "Test email", BookingRelevance)

    request = create.call_args.kwargs
    assert request["model"] == "test-model"
    assert request["response_format"]["json_schema"]["schema"] == BookingRelevance.model_json_schema()
    assert request["messages"][1] == {"role": "user", "content": "Test email"}
