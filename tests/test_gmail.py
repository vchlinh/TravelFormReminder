from base64 import urlsafe_b64encode
from datetime import date, datetime
from pathlib import Path
from unittest.mock import Mock
from zoneinfo import ZoneInfo

from streamlit.testing.v1 import AppTest

from travel_form import gmail
from travel_form.extraction import GeminiClient, GeminiRateLimitError
from travel_form.schemas import BookingRelevance, EmailFacts, WeekendPlan


ROOT = Path(__file__).resolve().parents[1]


def text_part(mime_type, text):
    return {"mimeType": mime_type, "body": {"data": urlsafe_b64encode(text.encode()).decode().rstrip("=")}}


def test_gmail_prefers_plain_text_and_skips_named_attachments():
    part = {"mimeType": "multipart/mixed", "parts": [
        {"mimeType": "multipart/alternative", "parts": [
            text_part("text/html", "<p>HTML copy</p>"), text_part("text/plain", "Plain itinerary"),
        ]},
        {**text_part("text/plain", "Attached document"), "filename": "ticket.txt"},
    ]}
    assert gmail.message_text(part) == "Plain itinerary"


def test_oauth_saves_readonly_token_and_refreshes_it(tmp_path, monkeypatch):
    credentials_file, token_file = tmp_path / "credentials.json", tmp_path / "token.json"
    credentials_file.touch()
    monkeypatch.setattr(gmail, "CREDENTIALS_FILE", credentials_file)
    monkeypatch.setattr(gmail, "TOKEN_FILE", token_file)
    credentials = Mock(valid=True, granted_scopes=None, scopes=gmail.SCOPES)
    credentials.to_json.return_value = '{"token":"test-only"}'
    flow = Mock()
    flow.run_local_server.return_value = credentials
    consent = Mock(return_value=flow)
    load = Mock(return_value=credentials)
    monkeypatch.setattr(gmail.InstalledAppFlow, "from_client_secrets_file", consent)
    monkeypatch.setattr(gmail.Credentials, "from_authorized_user_file", load)
    monkeypatch.setattr(gmail, "build", Mock())

    gmail.open_gmail(authorize=True)
    consent.assert_called_once_with(credentials_file, gmail.SCOPES)
    assert token_file.read_text() == credentials.to_json.return_value
    assert token_file.stat().st_mode & 0o777 == 0o600

    credentials.valid = False
    gmail.open_gmail()
    load.assert_called_once_with(token_file)
    credentials.refresh.assert_called_once()
    flow.run_local_server.assert_called_once()


def test_gmail_scan_follows_pages_and_fills_the_draft(monkeypatch, tmp_path):
    token_file = tmp_path / "token.json"
    token_file.touch()
    monkeypatch.setattr(gmail, "TOKEN_FILE", token_file)
    service = Mock()
    messages = service.users().messages()
    messages.list.return_value.execute.side_effect = [
        {"messages": [{"id": "first"}], "nextPageToken": "more"},
        {"messages": [{"id": "second"}]},
    ]

    def get_message(*, id, format, **kwargs):
        payload = {"headers": [{"name": "Subject", "value": f"Rail booking {id}"},
                               {"name": "From", "value": "Alex Kim <alex.kim@university.example>"}]}
        if format == "full":
            payload.update(text_part("text/html", "<table><tr><td>Budapest</td><td>08:15</td></tr></table>"))
        return Mock(execute=Mock(return_value={"id": id, "internalDate": "1797436800000", "payload": payload}))

    messages.get.side_effect = get_message
    monkeypatch.setattr(gmail, "open_gmail", lambda **kwargs: gmail.GmailClient(service))
    model = Mock(side_effect=[
        BookingRelevance(has_specific_booking=False),
        BookingRelevance(has_specific_booking=True),
        EmailFacts.model_validate_json('''{
          "booking_type": "transportation", "status": "confirmed", "transportation": [{
            "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "2026-12-19",
            "departure_time": "08:15", "mode": "train", "service_number": "RJ 12"
          }]
        }'''),
    ])
    monkeypatch.setattr(GeminiClient, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(GeminiClient, "extract", lambda self, *args: model(*args))
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    messages.list.assert_not_called()
    assert all(heading.value != "Add emails" for heading in app.header)
    assert all(heading.value != "Add from Gmail" for heading in app.subheader)
    assert any(button.label == "Reconnect Gmail" for button in app.button)
    assert all(field.label != "Gmail search" for field in app.text_input)
    app.date_input[0].set_value(date(2026, 12, 19)).run()

    assert all(button.label != "Browse candidate emails" for button in app.button)
    next(button for button in app.button if button.label == "Find weekend travel").click().run()
    assert messages.list.call_args.kwargs["pageToken"] == "more"
    assert [call.kwargs["format"] for call in messages.get.call_args_list] == ["full", "full"]
    assert messages.get.call_args.kwargs == {"userId": "me", "id": "second", "format": "full"}
    assert any("Budapest 08:15" in block.value for block in app.code)
    assert all("Batch finished" not in item.value for item in app.success)
    assert "Budapest 08:15" in model.call_args.args[1]
    assert any(heading.value == "Source Email 1" for heading in app.subheader)
    assert any(item.value == "Subject · Rail booking second" for item in app.text)
    assert all("Gmail Message ID:" not in block.value for block in app.code)
    assert app.checkbox[0].value
    assert not app.exception
    assert app.text_input(key="answer:departure_from_budapest").value == "12/19/2026 08:15 AM"
    assert app.text_area(key="answer:transportation_numbers").value == "Budapest - Vienna · RJ 12"
    assert app.text_area(key="answer:companions").value == "Alex Kim"


def test_find_weekend_travel_filters_dates_and_fills_both_weekend_plans(monkeypatch):
    client = Mock(spec=gmail.GmailClient)
    client.search_emails.side_effect = [
        (["weekend", "weekday"], None),
        ([], None),
    ]

    def read_email(key):
        sender = "Alex Kim <akim41@university.example>" if key == "weekend" else "Sam Lee <sam.lee@gmail.com>"
        return f"Gmail Message ID: {key}\nSubject: Trip {key}\nFrom: {sender}\n\nBooking confirmation"

    client.read_email.side_effect = read_email
    monkeypatch.setattr(gmail, "open_gmail", lambda **kwargs: client)

    def extract(self, prompt, content, schema):
        if schema is BookingRelevance:
            return BookingRelevance(has_specific_booking=True)
        day = "20" if "Trip weekend" in content else "26"
        return EmailFacts.model_validate_json(f'''{{
          "booking_type": "transportation", "status": "confirmed", "transportation": [{{
            "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "2026-11-{day}",
            "departure_time": "08:15", "mode": "train", "service_number": "RJ {day}"
          }}]
        }}''')

    monkeypatch.setattr(GeminiClient, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(GeminiClient, "extract", extract)
    app = AppTest.from_file(str(ROOT / "app.py")).run()

    def find_button():
        return next(button for button in app.button if button.label == "Find weekend travel")

    assert find_button().disabled
    app.date_input[0].set_value(date(2026, 11, 20)).run()
    find_button().click().run()
    assert not app.exception
    tz = ZoneInfo("Europe/Budapest")
    start = int(datetime(2026, 11, 6, tzinfo=tz).timestamp()) - 1
    end = int(datetime(2026, 11, 21, tzinfo=tz).timestamp())
    assert client.search_emails.call_args.args[0].startswith(f"after:{start} before:{end} ")
    assert app.radio(key="answer:weekend_plan").value is WeekendPlan.TRAVELING
    assert len(app.checkbox) == 1
    assert app.text_area(key="answer:transportation_numbers").value == "Budapest - Vienna · RJ 20"
    assert app.text_area(key="answer:companions").value == "Alex Kim"

    app.date_input[0].set_value(date(2026, 11, 27)).run()
    assert app.radio(key="answer:weekend_plan").value is None
    assert not app.get("html")
    find_button().click().run()
    assert not app.exception
    assert app.radio(key="answer:weekend_plan").value is WeekendPlan.STAYING
    assert app.text_input(key="answer:name").value == "Linh Vu"
    assert not app.get("html")
    assert not app.checkbox


def test_partial_scan_keeps_the_draft_and_clears_errors_after_a_successful_retry(monkeypatch):
    client = Mock(spec=gmail.GmailClient)
    client.search_emails.return_value = (["booking", "first", "second", "third"], None)
    client.read_email.side_effect = lambda key: f"Gmail Message ID: {key}\n\nCandidate {key}"
    monkeypatch.setattr(gmail, "open_gmail", lambda **kwargs: client)
    facts = EmailFacts.model_validate_json('''{
      "booking_type": "transportation", "status": "confirmed", "transportation": [{
        "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "2026-11-20",
        "departure_time": "08:15", "mode": "train", "service_number": "RJ 20"
      }]
    }''')
    model = Mock(side_effect=[
        BookingRelevance(has_specific_booking=True), facts,
        *[ValueError("Gemini request failed (503).") for _ in range(3)],
        *[BookingRelevance(has_specific_booking=False) for _ in range(3)],
    ])
    monkeypatch.setattr(GeminiClient, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(GeminiClient, "extract", lambda self, *args: model(*args))
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.date_input[0].set_value(date(2026, 11, 20)).run()

    def scan():
        next(button for button in app.button if button.label == "Find weekend travel").click().run()
        assert not app.exception

    scan()
    assert app.text_input(key="answer:departure_from_budapest").value == "11/20/2026 08:15 AM"
    assert not app.error
    details = next(item for item in app.expander if item.label == "Unchecked Gmail candidates")
    assert details.text[0].value == "3 × Gemini request failed (503)."
    assert any("1 of 4 candidates checked" in item.value for item in app.markdown)

    app.date_input[0].set_value(date(2026, 11, 27)).run()
    assert not app.error
    assert all(item.label != "Unchecked Gmail candidates" for item in app.expander)
    app.date_input[0].set_value(date(2026, 11, 20)).run()
    scan()
    assert any("Scan complete · 4 candidates checked" in item.value for item in app.markdown)
    assert app.text_input(key="answer:departure_from_budapest").value == "11/20/2026 08:15 AM"
    assert not app.error
    assert all(item.label != "Unchecked Gmail candidates" for item in app.expander)
    assert client.read_email.call_count == 4
    assert model.call_count == 8


def test_weekend_scan_pauses_for_gemini_quota_and_resumes_in_batches(monkeypatch):
    client = Mock(spec=gmail.GmailClient)
    client.search_emails.return_value = ([str(i) for i in range(6)], None)
    client.read_email.side_effect = lambda key: f"Gmail Message ID: {key}\n\nCandidate {key}"
    monkeypatch.setattr(gmail, "open_gmail", lambda **kwargs: client)
    unrelated = BookingRelevance(has_specific_booking=False)
    model = Mock(side_effect=[unrelated, GeminiRateLimitError("Gemini quota reached"), *([unrelated] * 5)])
    monkeypatch.setattr(GeminiClient, "__init__", lambda self, **kwargs: None)
    monkeypatch.setattr(GeminiClient, "extract", lambda self, *args: model(*args))
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.date_input[0].set_value(date(2026, 11, 20)).run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    click("Find weekend travel")
    client.search_emails.assert_called_once()
    assert client.read_email.call_count == 5
    assert model.call_count == 2
    assert app.radio(key="answer:weekend_plan").value is None
    assert any("Gemini quota reached" in item.value for item in app.error)
    assert any("Resume with candidates 1–5 of 6" in item.value for item in app.markdown)

    click("Continue weekend scan")
    assert client.read_email.call_count == 6
    assert model.call_count == 7
    assert app.radio(key="answer:weekend_plan").value is WeekendPlan.STAYING
    assert any("Scan complete · 6 candidates checked" in item.value for item in app.markdown)
    assert all(button.label != "Continue weekend scan" for button in app.button)
