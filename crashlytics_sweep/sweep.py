"""Plan bucket filings and backlink repairs before applying either."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .bucket import Bucket, tracking_note, tracking_number
from .firebase import CrashlyticsClient
from .github import GitHubIssues
from .response import SweepError


@dataclass(frozen=True)
class Filing:
    bucket: Bucket
    existing_issue: int | None


def _plan(
    firebase: CrashlyticsClient,
    github: GitHubIssues,
    app_id: str,
    start: str,
    end: str,
) -> list[Filing]:
    missing: dict[str, Bucket] = {}
    seen: set[str] = set()
    for group in firebase.top_issues(start, end):
        bucket = Bucket.from_group(app_id, group)
        if bucket.issue_id in seen:
            raise SweepError(f"Crashlytics returned duplicate bucket {bucket.issue_id}")
        seen.add(bucket.issue_id)
        notes = firebase.list_notes(bucket.issue_id)
        if tracking_number(github.repository_id, notes) is None:
            missing[bucket.marker] = bucket
    print(f"Read {len(seen)} Crashlytics buckets")
    if not missing:
        return []

    existing = github.issue_markers(set(missing))
    return [Filing(bucket, existing.get(marker)) for marker, bucket in missing.items()]


def run_sweep(
    firebase: CrashlyticsClient,
    github: GitHubIssues,
    app_id: str,
    *,
    now: datetime,
    lookback_days: int,
    max_file: int,
    file: bool,
) -> None:
    end = now.astimezone(UTC).replace(microsecond=0)
    start = end - timedelta(days=lookback_days)
    print(f"Crashlytics window {start.isoformat()} to {end.isoformat()}")
    plan = _plan(firebase, github, app_id, start.isoformat(), end.isoformat())
    created = sum(filing.existing_issue is None for filing in plan)
    print(f"Plan: {created} new issues, {len(plan) - created} backlink repairs")
    for filing in plan:
        issue = filing.existing_issue
        if issue is None:
            print(f"  File bucket {filing.bucket.issue_id}")
        else:
            print(f"  Link bucket {filing.bucket.issue_id} to issue #{issue}")
    if created > max_file:
        raise SweepError(f"Filing cap exceeded ({created} > {max_file})")
    if not file:
        return

    if created:
        github.check_filing()
    for filing in plan:
        issue = filing.existing_issue
        if issue is None:
            issue = github.create_issue(
                filing.bucket.issue_title, filing.bucket.issue_body
            )
            print(f"Created issue #{issue} for bucket {filing.bucket.issue_id}")
        note = tracking_note(github.name, github.repository_id, issue)
        try:
            firebase.create_note(filing.bucket.issue_id, note)
        except SweepError as exc:
            raise SweepError(
                f"{exc}. If the bucket is outside the report, add this note "
                f"at {filing.bucket.console_uri}: {note}"
            ) from None
        print(f"Linked bucket {filing.bucket.issue_id} to issue #{issue}")
