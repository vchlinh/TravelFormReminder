from datetime import date
from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from travel_form import gmail
from travel_form.extraction import GeminiClient, GeminiRateLimitError
from travel_form.schemas import EmailFacts, WeekendPlan


APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_gmail_retries_unchecked_emails_and_keeps_prefilled_bookings(monkeypatch):
    mailbox = Mock(spec=gmail.GmailClient)
    mailbox.search_emails.side_effect = [
        (["stay", "bus"], "next-page"),
        (["bus", "promotion", "later", "notice"], None),
    ]
    mailbox.read_email.side_effect = lambda key: (
        f"Gmail Message ID: {key}\nSubject: {key}\nFrom: Alex Kim <alex.kim@gmail.com>\n\n{key}"
    )
    connect = Mock(return_value=mailbox)
    monkeypatch.setattr(gmail, "open_gmail", connect)
    monkeypatch.setattr(GeminiClient, "__init__", lambda self, **kwargs: None)

    stay = EmailFacts.model_validate_json('''{
        "booking_type": "accommodation", "status": "confirmed",
        "accommodations": [{"name": "Example Hotel", "check_in_date": "2026-11-20"}]
    }''')
    bus = EmailFacts.model_validate_json('''{
        "booking_type": "transportation", "status": "confirmed", "transportation": [{
            "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "2026-11-20",
            "departure_time": "08:15", "mode": "bus", "service_number": "N123"
        }]
    }''')
    promotion = EmailFacts.model_validate_json('{"booking_type":"unrelated","status":"not_applicable"}')
    later = EmailFacts.model_validate_json('''{
        "booking_type": "transportation", "status": "confirmed",
        "transportation": [{"mode": "bus", "departure_date": "2026-11-26"}]
    }''')
    notice = EmailFacts.model_validate_json('{"booking_type":"transportation","status":"schedule_changed"}')
    model = Mock(side_effect=[stay, GeminiRateLimitError("Gemini quota reached"), bus, promotion, later, notice])
    monkeypatch.setattr(GeminiClient, "extract", lambda self, content: model(content))

    app = AppTest.from_file(APP).run()
    app.sidebar.date_input[0].set_value(date(2026, 11, 20)).run()
    app.session_state["gmail_scan"] = {"ids": (["old"], None), "errors": {}}
    app.sidebar.button(key="find_weekend_travel_button").click().run()

    assert not app.exception
    assert app.main.text_area(key="answer:accommodations").value == "Example Hotel"
    assert app.sidebar.button(key="find_weekend_travel_button").label == "Retry"
    assert any("Gemini quota reached" in item.value for item in app.warning)
    assert mailbox.read_email.call_count == 2

    app.sidebar.button(key="find_weekend_travel_button").click().run()

    assert not app.exception
    assert app.sidebar.button(key="find_weekend_travel_button").label == "Find weekend travel"
    assert app.main.radio(key="answer:weekend_plan").value == WeekendPlan.TRAVELING
    assert app.main.text_input(key="answer:departure_from_budapest").value == "11/20/2026 08:15 AM"
    assert app.main.text_area(key="answer:companions").value == "Alex Kim"
    outcomes = next(box for box in app.sidebar.expander if box.label == "Gmail scan outcomes")
    assert [row.value for row in outcomes.text][-3:] == [
        "promotion\nClassified as unrelated",
        "later\nTravel dates outside the selected weekend",
        "notice\nUndated notice · review the original email",
    ]
    query = mailbox.search_emails.call_args_list[0].args[0]
    mailbox.search_emails.assert_called_with(query, "next-page")
    assert mailbox.search_emails.call_count == 2
    assert [entry.args[0] for entry in mailbox.read_email.call_args_list] == [
        "stay", "bus", "bus", "promotion", "later", "notice",
    ]
    assert connect.call_count == 2
    assert model.call_count == 6


def test_empty_gmail_scan_leaves_weekend_plan_blank(monkeypatch):
    mailbox = Mock(spec=gmail.GmailClient)
    mailbox.search_emails.return_value = ([], None)
    monkeypatch.setattr(gmail, "open_gmail", lambda: mailbox)

    app = AppTest.from_file(APP).run()
    app.sidebar.date_input[0].set_value(date(2026, 11, 20)).run()
    app.sidebar.button(key="find_weekend_travel_button").click().run()

    assert not app.exception
    assert app.main.radio(key="answer:weekend_plan").value is None
    mailbox.read_email.assert_not_called()
