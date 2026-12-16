"""Development CLI for saved email extraction."""

import argparse
import json
import sys
from pathlib import Path

from travel_form.extraction import extract_email
from travel_form.gemini import GeminiClient
from travel_form.model_client import ModelError
from travel_form.ollama import OllamaClient


SAMPLE_DIRECTORY = Path(__file__).resolve().parent / "data" / "sample_emails"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Extract one saved email.")
    source.add_argument("--all", action="store_true", help="Extract all sample emails.")
    parser.add_argument("--provider", choices=["ollama", "gemini"], default="ollama",
                        help="Model provider. Gemini sends email content to Google's API.")
    parser.add_argument("--output-dir", type=Path, help="Also save the JSON in this directory.")
    args = parser.parse_args()

    # Follow --file data/sample_emails/email_10.txt from here. paths holds just that file.
    # --all fills the same list with every sample, and the loop handles each one separately.
    paths = sorted(SAMPLE_DIRECTORY.glob("*.txt")) if args.all else [args.file]
    if not paths:
        print("No sample emails found.", file=sys.stderr)
        return 1

    try:
        client = GeminiClient() if args.provider == "gemini" else OllamaClient()
    except ModelError as error:
        print(error, file=sys.stderr)
        return 1
    results = []
    failed = False
    for path in paths:
        try:
            # Next stop is extract_email() in travel_form/extraction.py.
            # It takes a path and returns an EmailExtraction with source metadata and facts.
            result = extract_email(path, client)
        except (OSError, ValueError, ModelError) as error:
            # A failed email goes to stderr. The loop can still collect results for later files.
            print(f"{path.name}: {error}", file=sys.stderr)
            failed = True
        else:
            # Back from extract_email(), turn the Python record into a JSON-ready dictionary.
            results.append(result.model_dump(mode="json"))

    if not results:
        return 1
    # Print one record for --file or the whole list for --all. Saving writes that same JSON.
    data = results if args.all else results[0]
    output = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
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
