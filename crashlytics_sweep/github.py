"""Read recovery markers from GitHub and file issues through the GitHub CLI."""

import json

from gh_transient import read_gh_pages, run_gh

from .response import SweepError, as_array, as_object, decode


class GitHubIssues:
    def __init__(self, repo: str) -> None:
        self.repo = repo
        self._endpoint = f"https://api.github.com/repos/{repo}/issues"

    def issue_markers(self, wanted: set[str]) -> dict[str, int]:
        found: dict[str, int] = {}
        # The REST list includes newly filed issues even before search indexes
        # them, which is when a failed backlink write most needs recovery.
        for page in read_gh_pages(f"{self._endpoint}?state=all&per_page=100"):
            for raw in as_array(decode(page, "List GitHub issues"), "GitHub issues"):
                issue = as_object(raw, "GitHub issue")
                if "pull_request" in issue:
                    continue
                body = issue.get("body")
                if body is None:
                    continue
                if not isinstance(body, str):
                    raise SweepError("GitHub issue body must be a string")
                for marker in wanted.intersection(body.splitlines()):
                    number = _issue_number(issue)
                    if marker in found and found[marker] != number:
                        raise SweepError(f"Multiple GitHub issues carry {marker}")
                    found[marker] = number
        return found

    def create_issue(self, title: str, body: str) -> int:
        # A timed-out POST may have landed. Recovery uses the issue marker on
        # the next run, so the write is sent only once here.
        raw = run_gh(
            ["api", self._endpoint, "--method", "POST", "--input", "-"],
            stdin=json.dumps({"title": title, "body": body}),
            confirm_http_status=True,
            retry_from_http_status=False,
        )
        return _issue_number(
            as_object(decode(raw, "Create GitHub issue"), "GitHub issue")
        )


def _issue_number(issue: dict[str, object]) -> int:
    number = issue.get("number")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise SweepError("GitHub issue number must be a positive integer")
    return number
