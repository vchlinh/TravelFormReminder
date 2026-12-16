"""Run structured extraction through Gemini's OpenAI-compatible API."""

import json
import os
from pathlib import Path

from dotenv import load_dotenv
from openai import APIError, APIStatusError, OpenAI
from pydantic import ValidationError

from travel_form.model_client import ModelError, Output


class GeminiClient:
    def __init__(self) -> None:
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ModelError("Set GEMINI_API_KEY in .env to use Gemini.")
        self.model = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
        self.client = OpenAI(
            api_key=key, base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            timeout=60, max_retries=0,
        )

    def extract(self, system_prompt: str, email_content: str, schema: type[Output]) -> Output:
        output_schema = schema.model_json_schema()
        prompt = system_prompt + "\n\nOutput JSON schema:\n" + json.dumps(output_schema)
        try:
            completion = self.client.chat.completions.create(
                model=self.model, temperature=0,
                messages=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": email_content},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": schema.__name__, "schema": output_schema},
                },
            )
        except APIStatusError as error:
            raise ModelError(f"Gemini returned HTTP {error.status_code} for {self.model}.") from None
        except APIError:
            raise ModelError("Could not complete the request to Gemini.") from None

        if not completion.choices:
            raise ModelError("Gemini returned no booking response.")
        choice = completion.choices[0]
        if not choice.message.content or choice.finish_reason != "stop":
            raise ModelError("Gemini returned an incomplete booking response.")
        try:
            return schema.model_validate_json(choice.message.content)
        except ValidationError as error:
            fields = ", ".join(
                ".".join(str(part) for part in item["loc"]) or "response"
                for item in error.errors(include_input=False)
            )
            raise ModelError(f"Gemini output failed schema validation at {fields}.") from None
