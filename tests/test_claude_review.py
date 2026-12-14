import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "claude-review/scripts/claude_review.py"
SPEC = importlib.util.spec_from_file_location("claude_review", SCRIPT)
REVIEW = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(REVIEW)
HEAD = "a" * 40
OLD_HEAD = "b" * 40
BEFORE = "2026-12-04T10:00:00Z"
TRIGGER = "2026-12-04T10:01:00Z"
AFTER = "2026-12-04T10:02:00Z"
SEVERITY = '<!-- bughunter-severity: {"nit":1,"normal":2,"pre_existing":0} -->'


def run(**overrides):
    return {
        "id": 7, "name": "Claude Code Review", "head_sha": HEAD, "status": "completed",
        "conclusion": "neutral", "started_at": AFTER, "html_url": "https://github.com/o/r/runs/7",
        "output": {"title": "Code review found 2 important issues", "text": f"src/app.py\n{SEVERITY}"},
        **overrides,
    }


def attempt(**overrides):
    return {
        "status": "triggered", "repo": "owner/repo", "pr": 123, "head": HEAD,
        "triggered_at": TRIGGER, "runs": [run(id=3, started_at=BEFORE)], **overrides,
    }


def evaluate(runs, state=None, head=HEAD):
    return REVIEW.evaluate(state or attempt(), head, runs)


def test_severity_comes_from_last_line_only():
    text = '<!-- bughunter-severity: {"nit":0,"normal":9,"pre_existing":0} -->\nnotes\n' + SEVERITY + "\n"
    assert REVIEW.severity(text) == {"nit": 1, "normal": 2, "pre_existing": 0}


@pytest.mark.parametrize("text", [None, "", "no marker here", SEVERITY + "\ntrailing prose"])
def test_missing_severity_line_returns_none(text):
    assert REVIEW.severity(text) is None


def test_completed_fresh_run_reports_counts():
    result = evaluate([run()])
    assert result["status"] == "review_ready"
    assert result["severity"] == {"nit": 1, "normal": 2, "pre_existing": 0}
    assert result["clean"] is False
    assert result["check_id"] == 7


def test_zero_important_findings_is_clean():
    text = '<!-- bughunter-severity: {"nit":3,"normal":0,"pre_existing":1} -->'
    result = evaluate([run(output={"title": "found 3 nits", "text": text})])
    assert result["clean"] is True


def test_run_from_before_trigger_is_ignored():
    assert evaluate([run(id=3, started_at=BEFORE)])["status"] == "pending"


def test_snapshotted_run_is_ignored_even_if_timestamps_look_fresh():
    state = attempt(runs=[run(id=7, started_at=AFTER)])
    assert evaluate([run(id=7, started_at=AFTER)], state=state)["status"] == "pending"


def test_other_check_names_are_ignored():
    assert evaluate([run(name="Build")])["status"] == "pending"


def test_run_for_another_commit_is_ignored():
    assert evaluate([run(head_sha=OLD_HEAD)])["status"] == "pending"


def test_running_review_stays_pending():
    result = evaluate([run(status="in_progress", conclusion=None)])
    assert result["status"] == "pending"


def test_newest_fresh_run_wins():
    newer = run(id=9, started_at="2026-12-04T10:05:00Z", status="in_progress", conclusion=None)
    assert evaluate([run(), newer])["status"] == "pending"


@pytest.mark.parametrize("conclusion", ["failure", "timed_out", "cancelled", "skipped"])
def test_unfinished_reviews_raise_with_the_check_title(conclusion):
    with pytest.raises(REVIEW.ReviewError, match="timed out"):
        evaluate([run(conclusion=conclusion, output={"title": "Claude Code Review timed out", "text": ""})])


def test_completed_run_without_severity_line_raises():
    with pytest.raises(REVIEW.ReviewError, match="severity"):
        evaluate([run(output={"title": "done", "text": "no counts"})])


def test_head_change_raises():
    with pytest.raises(REVIEW.ReviewError, match="head changed"):
        evaluate([run()], head=OLD_HEAD)


class FakeGitHub:
    def __init__(self, heads, runs_by_poll, details=None):
        self.heads = list(heads)
        self.runs_by_poll = list(runs_by_poll)
        self.details = details or {}
        self.posted = []

    def head(self, repo, pr):
        return self.heads.pop(0) if len(self.heads) > 1 else self.heads[0]

    def runs(self, repo, head):
        return self.runs_by_poll.pop(0) if len(self.runs_by_poll) > 1 else self.runs_by_poll[0]

    def run(self, repo, check_id):
        return self.details[check_id]

    def comment(self, repo, pr, body):
        self.posted.append(body)
        return {"id": 55, "created_at": TRIGGER}


def test_start_posts_one_trigger_and_records_state(tmp_path):
    github = FakeGitHub([HEAD], [[run(id=3, started_at=BEFORE)]])
    output = tmp_path / "attempt-1.json"
    result = REVIEW.start(github, "owner/repo", 123, output)
    saved = json.loads(output.read_text())
    assert github.posted == ["@claude review"]
    assert saved["head"] == HEAD and saved["triggered_at"] == TRIGGER
    assert [item["id"] for item in saved["runs"]] == [3]
    assert "runs" not in result


def test_start_refuses_to_overwrite_an_attempt(tmp_path):
    output = tmp_path / "attempt-1.json"
    output.write_text("{}")
    with pytest.raises(FileExistsError):
        REVIEW.start(FakeGitHub([HEAD], [[]]), "owner/repo", 123, output)
    assert output.read_text() == "{}"


def test_start_releases_reservation_when_it_fails_before_posting(tmp_path):
    class Broken(FakeGitHub):
        def runs(self, repo, head):
            raise REVIEW.ReviewError("api down")

    output = tmp_path / "attempt-1.json"
    github = Broken([HEAD], [[]])
    with pytest.raises(REVIEW.ReviewError):
        REVIEW.start(github, "owner/repo", 123, output)
    assert not output.exists() and github.posted == []


def test_wait_polls_until_review_is_ready_and_reads_details():
    listed = run(output={"title": "Code review found 2 important issues"})
    github = FakeGitHub([HEAD], [[], [run(status="in_progress", conclusion=None)], [listed]], {7: run()})
    ticks = iter(range(100))
    result = REVIEW.wait_for_review(github, attempt(), timeout=60, interval=1,
                                    clock=lambda: next(ticks), sleep=lambda _: None)
    assert result["status"] == "review_ready"
    assert result["severity"]["normal"] == 2


def test_wait_times_out_with_reason():
    github = FakeGitHub([HEAD], [[]])
    ticks = iter([0, 5, 11])
    with pytest.raises(REVIEW.ReviewError, match="timed out"):
        REVIEW.wait_for_review(github, attempt(), timeout=10, interval=5,
                               clock=lambda: next(ticks), sleep=lambda _: None)


def test_wait_rejects_unconfirmed_attempt():
    with pytest.raises(REVIEW.ReviewError, match="no confirmed trigger"):
        REVIEW.wait_for_review(FakeGitHub([HEAD], [[]]), attempt(status="preparing"), 10, 1)
