from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from travel_form import extraction
from travel_form.schemas import BookingType, EmailFacts


def test_gemini_extracts_once_and_python_keeps_the_source(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    provider = Mock()
    monkeypatch.setattr(extraction, "OpenAI", provider)
    request = provider.return_value.chat.completions.create
    request.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content='{"booking_type":"transportation","status":"confirmed"}'),
    )])

    result = extraction.extract_email_text(
        "Gmail Message ID: ticket-1\nSubject: Bus ticket\nFrom: Alex Kim <alex@example.com>\n\nBooked.",
        extraction.GeminiClient(),
    )

    assert result.metadata.gmail_message_id == "ticket-1"
    assert result.metadata.sender == "Alex Kim <alex@example.com>"
    assert result.facts.booking_type == BookingType.TRANSPORTATION
    request.assert_called_once()
    assert request.call_args.kwargs["messages"][-1]["content"] == "Subject: Bus ticket\n\nBody:\nBooked."
    assert request.call_args.kwargs["response_format"]["json_schema"]["schema"] == EmailFacts.model_json_schema()


def test_gemini_rejects_an_invalid_booking_response(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    provider = Mock()
    monkeypatch.setattr(extraction, "OpenAI", provider)
    provider.return_value.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="stop",
        message=SimpleNamespace(content='{"booking_type":"unrelated","status":"confirmed"}'),
    )])

    with pytest.raises(ValueError, match="invalid booking details"):
        extraction.GeminiClient().extract("A promotion")
