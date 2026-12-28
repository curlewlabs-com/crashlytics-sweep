"""Scope GitHub issue recovery and filing to a resolved repository."""

import json
from dataclasses import dataclass

from gh_transient import GhError, read_gh, read_gh_pages, run_gh

from .bucket import ISSUE_MARKER
from .github_routes import (
    github_issue_url,
    github_issues_url,
    github_repository_lookup_url,
    github_repository_url,
)
from .response import SweepError, as_array, as_object, decode, string_field

LABEL = "crashlytics-sweep"


@dataclass(frozen=True)
class GitHubIssues:
    name: str
    repository_id: int
    can_set_labels: bool

    @classmethod
    def resolve(cls, name: str) -> GitHubIssues:
        raw = read_gh(
            ["api", github_repository_lookup_url(name)], confirm_http_status=True
        )
        repo = as_object(decode(raw, "Resolve GitHub repository"), "GitHub repository")
        # The repository id outlives changes to the owner and name. Use it
        # for API calls as well, since a renamed slug can be reassigned.
        permissions = as_object(repo.get("permissions", {}), "GitHub permissions")
        return cls(
            string_field(repo, "full_name"),
            _positive_int(repo, "id"),
            permissions.get("push") is True,
        )

    @property
    def _endpoint(self) -> str:
        return github_repository_url(self.repository_id)

    def check_filing(self) -> None:
        if not self.can_set_labels:
            raise SweepError(
                f"Filing requires write access to set labels in {self.name}"
            )
        # GitHub can silently omit labels from issue creation; verify the
        # configured label exists before creating anything with it.
        try:
            read_gh(
                ["api", f"{self._endpoint}/labels/{LABEL}"], confirm_http_status=True
            )
        except GhError as exc:
            if exc.diagnostic.confirmed_http_status != 404:
                raise
            raise SweepError(f"Missing GitHub label {LABEL} in {self.name}") from None

    def issue_markers(self, wanted: set[str]) -> dict[str, int]:
        found: dict[str, int] = {}
        # Filter at the repository endpoint to avoid its unrelated issue and
        # PR history and to see filings before search has indexed them.
        url = f"{github_issues_url(self.repository_id)}?state=all&labels={LABEL}&per_page=100"
        for page in read_gh_pages(url):
            for raw in as_array(decode(page, "List sweep issues"), "GitHub issues"):
                issue = as_object(raw, "GitHub issue")
                if "pull_request" in issue or not _has_sweep_label(issue):
                    continue
                body = issue.get("body")
                if body is None:
                    continue
                if not isinstance(body, str):
                    raise SweepError("GitHub issue body must be a string")
                markers = [
                    line for line in body.splitlines() if line.startswith(ISSUE_MARKER)
                ]
                matches = wanted.intersection(markers)
                if not matches:
                    continue
                number = _positive_int(issue, "number")
                if len(markers) != 1:
                    raise SweepError(
                        f"GitHub issue #{number} has ambiguous Crashlytics markers"
                    )
                marker = markers[0]
                if marker in found and found[marker] != number:
                    raise SweepError(f"Multiple GitHub issues carry {marker}")
                found[marker] = number
        return found

    def create_issue(self, title: str, body: str) -> int:
        # A timed-out POST may have landed. Recovery uses the label and issue
        # marker on the next run, so the write is sent only once here.
        raw = run_gh(
            [
                "api",
                github_issues_url(self.repository_id),
                "--method",
                "POST",
                "--input",
                "-",
            ],
            stdin=json.dumps({"title": title, "body": body, "labels": [LABEL]}),
            confirm_http_status=True,
            retry_from_http_status=False,
        )
        issue = as_object(decode(raw, "Create GitHub issue"), "GitHub issue")
        number = _positive_int(issue, "number")
        if not _has_sweep_label(issue):
            raise SweepError(
                f"Issue {github_issue_url(self.repository_id, number)} was created "
                f"without the {LABEL} label. Read its html_url with gh api "
                "and add the label before rerunning."
            )
        return number


def _has_sweep_label(issue: dict[str, object]) -> bool:
    return any(
        string_field(as_object(label, "GitHub label"), "name").casefold() == LABEL
        for label in as_array(issue.get("labels", []), "GitHub labels")
    )


def _positive_int(fields: dict[str, object], key: str) -> int:
    value = fields.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SweepError(f"GitHub {key} must be a positive integer")
    return value
