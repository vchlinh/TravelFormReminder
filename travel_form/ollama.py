"""Call Ollama's structured chat API over loopback."""

import json
from http.client import HTTPConnection, HTTPException
from typing import TypeVar

from pydantic import BaseModel, ValidationError


Output = TypeVar("Output", bound=BaseModel)


class OllamaError(RuntimeError):
    """An inference or response validation failure."""


class OllamaClient:
    def __init__(self, *, timeout: float = 180):
        self.timeout = timeout
        self.model = "gemma3:4b"

    def extract(self, system_prompt: str, email_content: str, schema: type[Output]) -> Output:
        # extract_email_text() calls this method for both model steps. With BookingRelevance,
        # the schema asks for a yes-or-no answer. With EmailFacts, it asks for booking details.
        # Pydantic turns the chosen class into JSON Schema for Ollama's format parameter.
        output_schema = schema.model_json_schema()
        prompt = system_prompt + "\n\nOutput JSON schema:\n" + json.dumps(output_schema)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": email_content},
            ],
            "format": output_schema,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 8192},
        }
        # Send the generated schema, instructions, and email text to the local Ollama server.
        connection = HTTPConnection("127.0.0.1", 11434, timeout=self.timeout)
        try:
            connection.request(
                "POST", "/api/chat", json.dumps(payload),
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            body = response.read()
        except (OSError, HTTPException):
            raise OllamaError("Could not complete the request to local Ollama. Check that it is running.") from None
        finally:
            connection.close()

        if response.status == 404:
            raise OllamaError(f"Ollama could not find {self.model}. Run ollama pull {self.model}.")
        if response.status != 200:
            raise OllamaError(f"Local Ollama returned HTTP {response.status}.")

        # Read the outer response first. The model's answer is a JSON string inside
        # message.content, such as '{"has_specific_booking": true}' on the first call.
        try:
            envelope = json.loads(body)
            content = envelope["message"]["content"]
            if not isinstance(content, str) or envelope.get("done") is not True:
                raise ValueError
            if envelope.get("done_reason") == "length":
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise OllamaError("Ollama returned a malformed or incomplete chat response.") from None

        # Turn that string into a Python BookingRelevance or EmailFacts object and return
        # it to the extractor. Invalid answers raise OllamaError before the flow continues.
        try:
            return schema.model_validate_json(content)
        except ValidationError as error:
            locations = ", ".join(
                ".".join(str(part) for part in item["loc"]) or "response"
                for item in error.errors(include_input=False)
            )
            raise OllamaError(f"Ollama output failed schema validation at {locations}.") from None
