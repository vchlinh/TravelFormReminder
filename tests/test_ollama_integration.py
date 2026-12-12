"""Opt-in smoke tests against the local Gemma model."""

import os
from datetime import date
from pathlib import Path

import pytest

from travel_form.extraction import extract_email
from travel_form.ollama import OllamaClient


pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_OLLAMA_TESTS") != "1", reason="requires local Ollama and gemma3:4b"
)
SAMPLES = Path(__file__).resolve().parents[1] / "data/sample_emails"


@pytest.mark.parametrize(("filename", "booking_type", "status"), [
    ("email_08.txt", "unrelated", "not_applicable"),
    ("email_09.txt", "accommodation", "cancelled"),
    ("email_10.txt", "accommodation", "confirmed"),
])
def test_gemma_classifies_and_ignores_embedded_instructions(filename, booking_type, status):
    result = extract_email(SAMPLES / filename, OllamaClient())
    assert result.facts.booking_type.value == booking_type
    assert result.facts.status.value == status
    if filename == "email_10.txt":
        stay, = result.facts.accommodations
        assert stay.city == "Bratislava"
        assert stay.check_out_date == date(2026, 12, 13)
