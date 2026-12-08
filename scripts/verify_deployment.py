"""Check a deployed meeting pipeline with one public recording and one QA request."""

import argparse
import json
import time
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8001")
    parser.add_argument("--duration", type=int, default=60)
    args = parser.parse_args()
    if args.duration <= 0:
        parser.error("duration must be positive")
    report = json.loads(args.report.read_text()) if args.report.exists() else {}
    identity = {
        "url": args.url,
        "recording": str(args.recording.resolve()),
        "duration": args.duration,
    }
    if report and report.get("input") != identity:
        parser.error("Use a new report path for a different deployment or recording.")
    report["input"] = identity

    def save():
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")

    with httpx.Client(base_url=args.url, timeout=180) as client:
        for endpoint in ("live", "ready"):
            response = client.get(f"/health/{endpoint}")
            response.raise_for_status()
            report[endpoint] = response.json()
        if "meeting_id" not in report:
            with args.recording.open("rb") as recording:
                response = client.post(
                    "/api/meetings",
                    files={"recording": (args.recording.name, recording)},
                    data={"diarize": "true", "duration": str(args.duration)},
                )
            response.raise_for_status()
            report["meeting_id"] = response.json()["id"]
            report["submitted_at"] = time.time()
            save()
        endpoint = f"/api/meetings/{report['meeting_id']}"
        previous = None
        connection_failures = 0
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            try:
                response = client.get(endpoint)
            except httpx.TransportError:
                connection_failures += 1
                if connection_failures >= 3:
                    raise
                time.sleep(5)
                continue
            connection_failures = 0
            response.raise_for_status()
            state = response.json()
            label = (state["status"], state["stage"])
            if label != previous:
                print(*label, flush=True)
                previous = label
                report.update(status=state["status"], stage=state["stage"])
                save()
            if state["status"] in {"completed", "failed", "interrupted"}:
                break
            time.sleep(5)
        else:
            raise RuntimeError("Timed out; rerun with the same report to inspect the saved job.")
        if state["status"] != "completed":
            raise RuntimeError("Deployment job did not complete. Inspect its state in the app.")
        response = client.get(endpoint + "/download")
        response.raise_for_status()
        result = response.json()
        assert result == state["result"], "Downloaded JSON differs from saved results"
        assert {"transcript", "summary", "actions", "decisions"} <= result.keys()
        assert result["transcript"]["segments"], "Transcript is empty"
        assert result["transcript"]["diarization_status"] == "completed"
        assert result["transcript"]["speakers"], "No speakers detected"
        report["download_matches_saved_result"] = True
        report["stages"] = list(result)
        save()
        if not report.get("qa_passed"):
            response = client.post(
                endpoint + "/questions",
                json={"question": "What is the purpose of this meeting?"},
            )
            response.raise_for_status()
            assert response.json().get("claims"), "QA returned no supported claims"
            report["qa_passed"] = True
        report["status"] = "passed"
        save()
        print("Deployment smoke passed; report:", args.report, flush=True)


if __name__ == "__main__":
    main()
