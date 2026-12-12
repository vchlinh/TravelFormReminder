"""Development CLI for saved email extraction."""

import argparse
import json
import sys
from pathlib import Path

from travel_form.extraction import extract_email
from travel_form.ollama import OllamaClient, OllamaError


SAMPLE_DIRECTORY = Path(__file__).resolve().parent / "data" / "sample_emails"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--file", type=Path, help="Extract one saved email.")
    source.add_argument("--all", action="store_true", help="Extract all sample emails.")
    parser.add_argument("--output-dir", type=Path, help="Also save the JSON in this directory.")
    args = parser.parse_args()

    paths = sorted(SAMPLE_DIRECTORY.glob("*.txt")) if args.all else [args.file]
    if not paths:
        print("No sample emails found.", file=sys.stderr)
        return 1

    client = OllamaClient()
    results = []
    failed = False
    for path in paths:
        try:
            result = extract_email(path, client)
        except (OSError, ValueError, OllamaError) as error:
            print(f"{path.name}: {error}", file=sys.stderr)
            failed = True
        else:
            results.append(result.model_dump(mode="json"))

    if not results:
        return 1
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
