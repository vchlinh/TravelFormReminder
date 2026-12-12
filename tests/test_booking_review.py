from pathlib import Path
from runpy import run_path

from streamlit.testing.v1 import AppTest

from travel_form.schemas import EmailExtraction, WeekendPlan


ROOT = Path(__file__).resolve().parents[1]


def test_cancelled_accommodation_survives_schema_reload():
    # A separate load creates distinct Pydantic classes, like a Streamlit reload.
    previous = run_path(str(ROOT / "travel_form/schemas.py"))
    saved = previous["EmailExtraction"].model_validate_json("""
        {
          "metadata": {"email_id": "sample_009", "subject": "Your reservation has been cancelled"},
          "facts": {
            "booking_type": "accommodation", "status": "cancelled",
            "accommodations": [{"name": "Central City Hostel", "city": "Vienna"}]
          },
          "evidence": [{
            "field": "accommodations[0].name", "source_email_id": "sample_009",
            "excerpt": "Central City Hostel", "status": "matched"
          }]
        }
    """)
    assert not isinstance(saved, EmailExtraction)

    app = AppTest.from_file(str(ROOT / "app.py"))
    original = (ROOT / "data/sample_emails/email_09.txt").read_text(encoding="utf-8")
    app.session_state["emails"] = {"saved": ("email_09.txt", original, saved)}
    app.session_state["edits"] = {
        "name": "Alex",
        "weekend_plan": previous["WeekendPlan"].TRAVELING,
        "transportation_methods": [previous["TransportMode"].TRAIN],
    }

    for _ in range(2):
        app.run()
        assert not app.exception
        assert any("Central City Hostel" in item.value for item in app.markdown)
        assert not app.checkbox
        assert app.radio(key="answer:weekend_plan").value is WeekendPlan.TRAVELING
        assert app.text_input(key="answer:name").value == "Alex"

    name, source, serialized = app.session_state["emails"]["saved"]
    assert name == "email_09.txt" and source == original
    assert EmailExtraction.model_validate_json(serialized).evidence[0].status == "matched"
