"""Validate the sweep's operator inputs and run it against the selected targets."""

import argparse
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from gh_transient import GhError

from .firebase import CrashlyticsClient
from .github import GitHubIssues
from .login import FirebaseLogin
from .response import SweepError
from .sweep import run_sweep


def _repository(raw: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", raw) or raw.split("/")[1] in {
        ".",
        "..",
    }:
        raise argparse.ArgumentTypeError("expected a GitHub repository as OWNER/REPO")
    return raw.lower()


def _project_number(raw: str) -> str:
    if not re.fullmatch(r"[0-9]+", raw):
        raise argparse.ArgumentTypeError("expected a numeric Firebase project number")
    return raw


def _app_id(raw: str) -> str:
    if not re.fullmatch(r"1:[0-9]+:(android|ios):[A-Fa-f0-9]+", raw):
        raise argparse.ArgumentTypeError("expected a Firebase Android or iOS App ID")
    return raw


def _lookback_days(raw: str) -> int:
    days = int(raw)
    # topIssues refuses an interval that starts at least 90 days ago.
    if not 1 <= days <= 89:
        raise argparse.ArgumentTypeError("expected a lookback between 1 and 89 days")
    return days


def _max_file(raw: str) -> int:
    count = int(raw)
    if count < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative filing cap")
    return count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="File GitHub issues for Crashlytics buckets."
    )
    parser.add_argument("--project-number", type=_project_number, required=True)
    parser.add_argument("--app-id", type=_app_id, required=True)
    parser.add_argument("--repo", type=_repository, required=True)
    parser.add_argument("--lookback-days", type=_lookback_days, default=7)
    parser.add_argument("--max-file", type=_max_file, default=10)
    parser.add_argument(
        "--file", action="store_true", help="apply the plan (default: preview)"
    )
    args = parser.parse_args(argv)
    if args.app_id.split(":")[1] != args.project_number:
        parser.error("the Firebase App ID belongs to a different project number")

    try:
        firebase = CrashlyticsClient(
            args.project_number, args.app_id, FirebaseLogin.from_cli().token
        )
        print(f"Sweeping {args.app_id} into {args.repo}")
        run_sweep(
            firebase,
            GitHubIssues.resolve(args.repo),
            args.app_id,
            now=datetime.now(UTC),
            lookback_days=args.lookback_days,
            max_file=args.max_file,
            file=args.file,
        )
    except (GhError, SweepError) as exc:
        print(f"crashlytics-sweep: {exc}", file=sys.stderr)
        return 1
    return 0
