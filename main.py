"""Development CLI for saved email extraction."""

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from openai import APIError, OpenAI
from pydantic import ValidationError

from travel_form.extraction import extract_email
from travel_form.ollama import OllamaClient, OllamaError


PROJECT_ROOT = Path(__file__).resolve().parent
SAMPLE_DIRECTORY = PROJECT_ROOT / "data" / "sample_emails"


class GeminiClient:
    def __init__(self):
        load_dotenv(PROJECT_ROOT / ".env")
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ValueError("Set GEMINI_API_KEY in .env to use Gemini.")
        self.model = os.getenv("GEMINI_MODEL") or "gemini-3.5-flash-lite"
        self.client = OpenAI(
            api_key=key, base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
            timeout=60, max_retries=0,
        )

    def extract(self, system_prompt, email_content, schema):
        output_schema = schema.model_json_schema()
        prompt = system_prompt + "\n\nOutput JSON schema:\n" + json.dumps(output_schema)
        response = self.client.chat.completions.create(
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
        choice = response.choices[0] if response.choices else None
        if not choice or choice.finish_reason != "stop" or not choice.message.content:
            raise ValueError("Gemini returned an incomplete response.")
        try:
            return schema.model_validate_json(choice.message.content)
        except ValidationError:
            raise ValueError(f"Gemini returned invalid {schema.__name__} JSON.") from None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Extract one saved email.")
    source.add_argument("--all", action="store_true", help="Extract all sample emails.")
    parser.add_argument("--provider", choices=["ollama", "gemini"], default="ollama",
                        help="Gemini sends email content to Google's API.")
    parser.add_argument("--output-dir", type=Path, help="Also save the JSON in this directory.")
    args = parser.parse_args()

    paths = sorted(SAMPLE_DIRECTORY.glob("*.txt")) if args.all else [args.file]
    if not paths:
        print("No sample emails found.", file=sys.stderr)
        return 1

    try:
        client = GeminiClient() if args.provider == "gemini" else OllamaClient()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    results = []
    failed = False
    for path in paths:
        try:
            results.append(extract_email(path, client).model_dump(mode="json"))
        except APIError as error:
            reason = getattr(error, "status_code", type(error).__name__)
            print(f"{path.name}: Gemini request failed ({reason}).", file=sys.stderr)
            failed = True
        except (OSError, ValueError, OllamaError) as error:
            print(f"{path.name}: {error}", file=sys.stderr)
            failed = True

    if not results:
        return 1
    output = json.dumps(results if args.all else results[0], ensure_ascii=False, indent=2) + "\n"
    print(output, end="")
    if args.output_dir:
        try:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            filename = "extractions.json" if args.all else f"{args.file.stem}.json"
            (args.output_dir / filename).write_text(output, encoding="utf-8")
        except OSError as error:
            print(f"Could not save extraction results: {error}", file=sys.stderr)
            return 1
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
