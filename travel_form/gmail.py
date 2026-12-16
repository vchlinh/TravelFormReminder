"""Read Gmail messages for the local app without running extraction."""

import base64
from datetime import datetime, timezone
from email.header import decode_header, make_header
from email.message import Message
import os
from pathlib import Path

from bs4 import BeautifulSoup
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error
from oauthlib.oauth2 import OAuth2Error

from travel_form.schemas import EmailMetadata


SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
ROOT = Path(__file__).resolve().parents[1]
CREDENTIALS_FILE = ROOT / "credentials.json"
TOKEN_FILE = ROOT / "token.json"


class GmailError(RuntimeError):
    """Gmail authorization or retrieval could not be completed."""


def open_gmail(*, authorize: bool = False):
    """Reuse a saved read-only token. Open the consent screen only on request."""
    if not authorize and not TOKEN_FILE.is_file():
        raise GmailError("Connect Gmail first.")
    if authorize and not CREDENTIALS_FILE.is_file():
        raise GmailError("Save your Google Desktop OAuth client as credentials.json in the project folder.")

    try:
        if authorize:
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            credentials = flow.run_local_server(
                host="127.0.0.1", port=0, timeout_seconds=120, prompt="consent", authorization_prompt_message=None,
            )
        else:
            credentials = Credentials.from_authorized_user_file(TOKEN_FILE)

        if set(credentials.granted_scopes or credentials.scopes or []) != set(SCOPES):
            raise GmailError("Reconnect Gmail to grant only read-only access.")
        refresh = not credentials.valid
        if refresh:
            credentials.refresh(Request())
        if authorize or refresh:
            fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as token:
                os.fchmod(token.fileno(), 0o600)
                token.write(credentials.to_json())
        return GmailClient(build("gmail", "v1", credentials=credentials, cache_discovery=False))
    except (GoogleAuthError, OAuth2Error, WSGITimeoutError, HttpLib2Error, OSError, ValueError):
        raise GmailError("Gmail authorization failed. Check your Desktop OAuth setup and reconnect.") from None


def execute(request):
    try:
        return request.execute(num_retries=2)
    except HttpError as error:
        if error.resp.status == 401:
            raise GmailError("Gmail authorization expired. Reconnect Gmail and try again.") from None
        details = error.error_details
        reason = details[0].get("reason", "") if isinstance(details, list) and details and isinstance(details[0], dict) else ""
        suffix = f" ({reason})" if reason.isidentifier() else ""
        raise GmailError(f"Gmail request failed (HTTP {error.resp.status}){suffix}.") from None
    except (GoogleAuthError, HttpLib2Error, OSError):
        raise GmailError("Could not reach Gmail or refresh access. Try again or reconnect.") from None


def message_metadata(message) -> EmailMetadata:
    headers = {h["name"].lower(): h["value"] for h in message["payload"].get("headers", [])}
    subject = str(make_header(decode_header(headers.get("subject", ""))))
    sender = str(make_header(decode_header(headers.get("from", ""))))
    timestamp = message.get("internalDate")
    return EmailMetadata(
        email_id=message["id"], gmail_message_id=message["id"],
        subject=" ".join(subject.split()) or None, sender=" ".join(sender.split()) or None,
        received=datetime.fromtimestamp(int(timestamp) / 1000, timezone.utc) if timestamp else None,
    )


def message_text(part) -> str:
    mime_type = part.get("mimeType")
    headers = {h["name"].lower(): h["value"] for h in part.get("headers", [])}
    if part.get("filename") or headers.get("content-disposition", "").lower().startswith("attachment"):
        return ""
    parts = part.get("parts", [])
    if mime_type == "multipart/alternative":
        for option in sorted(parts, key=lambda item: item.get("mimeType") != "text/plain"):
            if text := message_text(option):
                return text
        return ""
    if mime_type == "multipart/related":
        return message_text(parts[0]) if parts else ""
    if mime_type and mime_type.startswith("multipart/"):
        return "\n\n".join(text for child in parts if (text := message_text(child)))
    data = part.get("body", {}).get("data")
    if mime_type not in ("text/plain", "text/html") or not data:
        return ""

    content_type = Message()
    content_type["Content-Type"] = headers.get("content-type", mime_type)
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        text = raw.decode(content_type.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        text = raw.decode("utf-8", errors="replace")
    if mime_type == "text/plain":
        return text.strip()

    soup = BeautifulSoup(text, "html.parser")
    for tag in soup.find_all(["head", "script", "style", "noscript"]):
        tag.decompose()
    for tag in soup.find_all(["p", "div", "br", "li", "tr", "h1", "h2", "h3"]):
        tag.insert_after("\n")
    for tag in soup.find_all(["td", "th"]):
        tag.insert_after(" ")
    return "\n".join(line for raw_line in soup.get_text().splitlines() if (line := " ".join(raw_line.split())))


class GmailClient:
    def __init__(self, service):
        self.messages = service.users().messages()

    def search_emails(self, query: str, page_token: str | None = None, *, headers=True):
        """Return a page of candidate IDs, with optional headers for manual browsing."""
        page = execute(self.messages.list(userId="me", q=query, maxResults=10, pageToken=page_token))
        if not headers:
            return [EmailMetadata(email_id=item["id"]) for item in page.get("messages", [])], page.get("nextPageToken")
        emails = [message_metadata(execute(self.messages.get(
            userId="me", id=item["id"], format="metadata", metadataHeaders=["Subject", "From"],
        ))) for item in page.get("messages", [])]
        return emails, page.get("nextPageToken")

    def read_email(self, message_id: str) -> str:
        """Convert a Gmail message to the existing saved-text email format."""
        message = execute(self.messages.get(userId="me", id=message_id, format="full"))
        source = message_metadata(message)
        body = message_text(message["payload"])
        if not body.strip():
            raise GmailError("This message has no readable body. Separate attachments are skipped.")

        lines = [f"Gmail Message ID: {source.gmail_message_id}"]
        if source.subject:
            lines.append(f"Subject: {source.subject}")
        if source.sender:
            lines.append(f"From: {source.sender}")
        if source.received:
            lines.append(f"Received: {source.received.isoformat()}")
        return "\n".join(lines) + "\n\n" + body
