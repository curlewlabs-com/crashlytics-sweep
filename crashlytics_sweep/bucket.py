"""Read bucket summaries from topIssues and define their cross-link identity."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .response import SweepError, as_array, as_object, string_field

ISSUE_MARKER = "Crashlytics-Issue: "
_CONSOLE_URI = re.compile(
    r"https://console\.firebase\.google\.com/[^\s<>\x00-\x1f\x7f]+"
)
_ISSUE_ID = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class Bucket:
    app_id: str
    issue_id: str
    console_uri: str
    title: str
    events: int
    users: int

    @classmethod
    def from_group(cls, app_id: str, group: dict[str, object]) -> Bucket:
        issue = as_object(group.get("issue"), "Crashlytics issue")
        issue_id = string_field(issue, "id")
        if not _ISSUE_ID.fullmatch(issue_id):
            raise SweepError("Crashlytics issue has an invalid id")
        console_uri = string_field(issue, "uri")
        if not _CONSOLE_URI.fullmatch(console_uri):
            raise SweepError(f"Crashlytics issue {issue_id} has an invalid console URI")

        metrics = as_array(group.get("metrics"), "Crashlytics metrics")
        if len(metrics) != 1:
            raise SweepError(
                f"Expected one metrics entry for Crashlytics issue {issue_id}"
            )
        counts = as_object(metrics[0], "Crashlytics metrics entry")
        title = " ".join(string_field(issue, "title").split())
        return cls(
            app_id,
            issue_id,
            console_uri,
            title,
            _count(counts, "eventsCount"),
            _count(counts, "impactedUsersCount"),
        )

    @property
    def marker(self) -> str:
        # Bucket ids belong to an app. Window bounds and titles change on
        # later reads of the same bucket.
        return f"{ISSUE_MARKER}{self.app_id} {self.issue_id}"

    @property
    def issue_title(self) -> str:
        return f"Crashlytics: {self.title or self.issue_id}"[:240]

    @property
    def issue_body(self) -> str:
        return (
            f"{self.marker}\n\n"
            f"Crashlytics console: <{self.console_uri}>\n\n"
            f"Report window impact: {self.events} events, {self.users} users.\n"
        )


def _count(metrics: dict[str, object], key: str) -> int:
    # Protobuf int64 fields arrive as decimal strings and can omit zero.
    value = metrics.get(key, "0")
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value):
        return int(value)
    raise SweepError(f"Crashlytics metric {key} must be a decimal count")


def github_repository_url(repository_id: int) -> str:
    return f"https://api.github.com/repositories/{repository_id}"


def github_issue_url(repository_id: int, number: int) -> str:
    return f"{github_repository_url(repository_id)}/issues/{number}"


def tracking_note(repository_id: int, number: int) -> str:
    return f"[tracked -> {github_issue_url(repository_id, number)}]"


def tracking_number(repository_id: int, notes: list[dict[str, object]]) -> int | None:
    # The API locator stays tied to the repository even after slug reuse.
    issue_root = re.escape(github_repository_url(repository_id))
    pattern = re.compile(rf"\[tracked -> {issue_root}/issues/([1-9][0-9]{{0,18}})\]")
    for note in notes:
        match = pattern.fullmatch(string_field(note, "body"))
        if match:
            return int(match[1])
    return None
