"""Uploads a document to a running API and prints the result.

uv run python scripts/smoke.py [file] [--base-url http://localhost:3000] [--timeout 60]
"""

import argparse
import json
import mimetypes
import sys
import time
from pathlib import Path

import httpx

FIXTURE = Path(__file__).parents[1] / "tests" / "fixtures" / "clinical-one-page.pdf"


def main() -> int:
    parser = argparse.ArgumentParser(description="Uploads a document and waits for its result")
    parser.add_argument("file", nargs="?", type=Path, default=FIXTURE)
    parser.add_argument("--base-url", default="http://localhost:3000")
    parser.add_argument("--timeout", type=float, default=60, help="seconds to wait for the worker")
    args = parser.parse_args()

    mime_type = mimetypes.guess_type(args.file.name)[0] or "application/octet-stream"
    with httpx.Client(base_url=args.base_url, timeout=30) as http:
        try:
            health = http.get("/health").raise_for_status().json()
        except httpx.ConnectError:
            print(f"No API at {args.base_url}", file=sys.stderr)
            return 1
        print(f"API: {health['status']} ({health['runtimeMode']} mode)")

        response = http.post(
            "/v1/parsing/jobs", files={"file": (args.file.name, args.file.read_bytes(), mime_type)}
        )
        if response.is_error:
            print(f"Upload rejected ({response.status_code}): {response.text}", file=sys.stderr)
            return 1
        job = f"/v1/parsing/jobs/{response.json()['jobId']}"
        print(f"Job: {args.base_url}{job}")

        deadline = time.monotonic() + args.timeout
        while (status := http.get(job).raise_for_status().json()["status"]) not in ("COMPLETED", "PARTIAL"):
            if status == "FAILED" or time.monotonic() > deadline:
                print(f"No result: the job is {status}", file=sys.stderr)
                return 1
            time.sleep(1)

        result = http.get(f"{job}/result").raise_for_status().json()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
