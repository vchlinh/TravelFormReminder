from base64 import urlsafe_b64encode
from pathlib import Path
from unittest.mock import Mock

from streamlit.testing.v1 import AppTest

from travel_form import gmail
from travel_form.extraction import GeminiClient
from travel_form.schemas import BookingRelevance, EmailFacts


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


def test_gmail_search_preview_and_extract_fill_the_draft(monkeypatch):
    service = Mock()
    messages = service.users().messages()
    messages.list.return_value.execute.side_effect = [
        {"messages": [{"id": "first"}], "nextPageToken": "more"},
        {"messages": [{"id": "second"}]},
    ]

    def get_message(*, id, format, **kwargs):
        payload = {"headers": [{"name": "Subject", "value": f"Rail booking {id}"},
                               {"name": "From", "value": "tickets@example.com"}]}
        if format == "full":
            payload.update(text_part("text/html", "<table><tr><td>Budapest</td><td>08:15</td></tr></table>"))
        return Mock(execute=Mock(return_value={"id": id, "internalDate": "1797436800000", "payload": payload}))

    messages.get.side_effect = get_message
    monkeypatch.setattr(gmail, "open_gmail", lambda **kwargs: gmail.GmailClient(service))
    model = Mock(side_effect=[
        BookingRelevance(has_specific_booking=True),
        EmailFacts.model_validate_json('''{
          "booking_type": "transportation", "status": "confirmed", "transportation": [{
            "departure_city": "Budapest", "arrival_city": "Vienna", "departure_date": "2026-12-19",
            "departure_time": "08:15", "mode": "train", "service_number": "RJ 12"
          }]
        }'''),
    ])
    monkeypatch.setattr(GeminiClient, "__init__", lambda self: None)
    monkeypatch.setattr(GeminiClient, "extract", lambda self, *args: model(*args))
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    messages.list.assert_not_called()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    click("Search Gmail")
    click("Load more Gmail results")
    assert messages.list.call_args.kwargs["pageToken"] == "more"
    assert [call.kwargs["format"] for call in messages.get.call_args_list] == ["metadata", "metadata"]
    app.multiselect(key="gmail_selection:0").set_value(["second"]).run()
    click("Preview selected Gmail emails")
    assert messages.get.call_args.kwargs == {"userId": "me", "id": "second", "format": "full"}
    assert any("Budapest 08:15" in block.value for block in app.code)
    model.assert_not_called()

    click("Extract selected Gmail emails")
    assert messages.get.call_count == 3
    assert "Budapest 08:15" in model.call_args.args[1]
    assert any("Gmail message ID · second" == item.value for item in app.text)
    app.checkbox[0].check().run()
    assert not app.exception
    assert app.text_input(key="answer:departure_from_budapest").value == "12/19/2026 08:15 AM"
    assert app.text_area(key="answer:transportation_numbers").value == "Budapest - Vienna · RJ 12"
