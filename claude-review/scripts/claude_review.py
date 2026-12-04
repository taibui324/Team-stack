#!/usr/bin/env python3
"""Trigger and wait for a Claude Code Review of one GitHub PR revision."""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path


CHECK_NAME = "Claude Code Review"
TRIGGER = "@claude review"
SEVERITY_LINE = re.compile(r"^<!-- bughunter-severity: (.*) -->$")
UNFINISHED = ("failure", "timed_out", "cancelled", "skipped", "stale", "action_required")


class ReviewError(RuntimeError):
    pass


def severity(text):
    """Read the counts from the last line of the check run's Details text."""
    lines = (text or "").rstrip("\n").split("\n")
    match = SEVERITY_LINE.match(lines[-1].strip())
    return json.loads(match[1]) if match else None


def evaluate(attempt, current_head, runs):
    """Return the finished review for this attempt, or a reason to keep waiting."""
    if current_head != attempt["head"]:
        raise ReviewError("PR head changed; start a new attempt for the new revision")
    seen = {(item["id"], item.get("started_at")) for item in attempt["runs"]}
    fresh = [
        item for item in runs
        if item.get("name") == CHECK_NAME
        and item.get("head_sha") == current_head
        and (item.get("started_at") or "") >= attempt["triggered_at"]
        and (item["id"], item.get("started_at")) not in seen
    ]
    latest = max(fresh, key=lambda item: (item["started_at"], item["id"]), default=None)
    if latest is None:
        return {"status": "pending", "reason": "no Claude Code Review run started after the trigger"}
    if latest.get("status") != "completed":
        return {"status": "pending", "reason": f"review run {latest['id']} is {latest.get('status')}"}
    title = (latest.get("output") or {}).get("title") or ""
    if latest.get("conclusion") in UNFINISHED:
        raise ReviewError(f"review did not finish ({latest['conclusion']}): {title}")
    counts = severity((latest.get("output") or {}).get("text"))
    if counts is None:
        raise ReviewError(f"review run {latest['id']} has no severity line: {title}")
    return {
        "status": "review_ready", "head": current_head, "check_id": latest["id"],
        "title": title, "url": latest.get("html_url"), "severity": counts,
        "clean": counts.get("normal", 0) == 0,
    }


class GitHub:
    def command(self, *args):
        result = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise ReviewError(result.stderr.strip() or "gh command failed")
        return json.loads(result.stdout)

    def head(self, repo, pr):
        return self.command("api", f"repos/{repo}/pulls/{pr}")["head"]["sha"]

    def runs(self, repo, head):
        pages = self.command(
            "api", "--paginate", "--slurp",
            f"repos/{repo}/commits/{head}/check-runs?per_page=100&filter=all",
        )
        return [item for page in pages for item in page["check_runs"]]

    def run(self, repo, check_id):
        return self.command("api", f"repos/{repo}/check-runs/{check_id}")

    def comment(self, repo, pr, body):
        return self.command(
            "api", f"repos/{repo}/issues/{pr}/comments", "--method", "POST", "-f", f"body={body}",
        )


def start(github, repo, pr, output):
    # Reserve the path before posting so rerunning the command cannot post twice.
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x") as stream:
        json.dump({"status": "preparing", "repo": repo, "pr": pr}, stream)
    try:
        head = github.head(repo, pr)
        runs = [item for item in github.runs(repo, head) if item.get("name") == CHECK_NAME]
    except BaseException:
        output.unlink()
        raise
    comment = github.comment(repo, pr, TRIGGER)
    attempt = {
        "status": "triggered", "repo": repo, "pr": pr, "head": head,
        "trigger_id": comment["id"], "triggered_at": comment["created_at"], "runs": runs,
    }
    output.write_text(json.dumps(attempt, indent=2) + "\n")
    return {key: value for key, value in attempt.items() if key != "runs"}


def wait_for_review(github, attempt, timeout, interval, clock=time.monotonic, sleep=time.sleep):
    if attempt.get("status") != "triggered":
        raise ReviewError("attempt has no confirmed trigger; inspect the PR before retrying")
    deadline = clock() + timeout
    while True:
        head = github.head(attempt["repo"], attempt["pr"])
        runs = github.runs(attempt["repo"], head)
        # The list endpoint may omit Details text, so read finished runs individually.
        runs = [
            github.run(attempt["repo"], item["id"])
            if item.get("name") == CHECK_NAME and item.get("status") == "completed" else item
            for item in runs
        ]
        result = evaluate(attempt, head, runs)
        if result["status"] == "review_ready":
            return result
        remaining = deadline - clock()
        if remaining <= 0:
            raise ReviewError(f"review timed out: {result['reason']}")
        sleep(min(interval, remaining))


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    begin = commands.add_parser("start", help="record the PR state and post one @claude review comment")
    begin.add_argument("--repo", required=True, help="owner/repository")
    begin.add_argument("--pr", type=positive, required=True)
    begin.add_argument("--output", type=Path, required=True)
    wait = commands.add_parser("wait", help="read results without posting another trigger")
    wait.add_argument("attempt", type=Path)
    wait.add_argument("--timeout", type=positive, default=1800)
    wait.add_argument("--interval", type=positive, default=30)
    args = parser.parse_args()
    github = GitHub()
    try:
        if args.command == "start":
            result = start(github, args.repo, args.pr, args.output)
        else:
            result = wait_for_review(github, json.loads(args.attempt.read_text()), args.timeout, args.interval)
        print(json.dumps(result, indent=2))
        return 0
    except (ReviewError, OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(json.dumps({"status": "error", "message": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
