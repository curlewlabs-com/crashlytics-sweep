import contextlib
import io
import json
import unittest
import urllib.parse
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from crashlytics_sweep.firebase import CrashlyticsClient
from crashlytics_sweep.github import LABEL, GitHubIssues
from crashlytics_sweep.response import SweepError
from crashlytics_sweep.sweep import run_sweep

APP_ID = "1:123456789012:ios:0123456789abcdef"
REPO = "octo-org/mobile"
REPO_ID = 12345
REPO_API = f"https://api.github.com/repositories/{REPO_ID}"
ISSUE_ID = "sample-bucket"
MARKER = f"Crashlytics-Issue: {APP_ID} {ISSUE_ID}"
# The reporting window spans a different UTC date than its local end date.
NOW = datetime(2026, 4, 3, 22, 30, tzinfo=timezone(timedelta(hours=-7)))


class SweepTest(unittest.TestCase):
    def setUp(self) -> None:
        self.note: str | None = None
        self.reject_note = False
        self.repo_issues: list[dict[str, object]] = []
        self.filed_titles: list[object] = []
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def _firebase(
        self, method: str, url: str, payload: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        address = urllib.parse.urlparse(url)
        if address.path.endswith("/reports/topIssues"):
            query = urllib.parse.parse_qs(address.query)
            self.assertEqual(
                query["filter.interval.endTime"], ["2026-04-04T05:30:00+00:00"]
            )
            self.assertEqual(
                query["filter.interval.startTime"], ["2026-03-28T05:30:00+00:00"]
            )
            return 200, json.dumps(
                {
                    "groups": [
                        {
                            "issue": {
                                "id": ISSUE_ID,
                                "uri": "https://console.firebase.google.com/project/example/crashlytics/app/sample",
                                "title": "ExampleIssue",
                            },
                            "metrics": [
                                {"eventsCount": "9", "impactedUsersCount": "5"}
                            ],
                        }
                    ]
                }
            ).encode()
        if method == "GET":
            notes = [{"body": self.note}] if self.note is not None else []
            return 200, json.dumps({"notes": notes}).encode()
        assert payload is not None
        if self.reject_note:
            return 503, b""
        body: dict[str, str] = json.loads(payload)
        self.note = body["body"]
        return 200, b"{}"

    def _read_gh(self, args: list[str], *, confirm_http_status: bool) -> str:
        if args == ["api", f"https://api.github.com/repos/{REPO}"]:
            return json.dumps(
                {"id": REPO_ID, "full_name": REPO, "permissions": {"push": True}}
            )
        self.assertEqual(args, ["api", f"{REPO_API}/labels/{LABEL}"])
        return json.dumps({"name": LABEL})

    def _issue_pages(self, url: str) -> tuple[bytes, ...]:
        address = urllib.parse.urlsplit(url)
        self.assertEqual(
            f"{address.scheme}://{address.netloc}{address.path}", f"{REPO_API}/issues"
        )
        query = urllib.parse.parse_qs(address.query)
        self.assertEqual(query["labels"], [LABEL])
        state = query.get("state", ["open"])[0]
        visible = [
            issue
            for issue in self.repo_issues
            if state == "all" or issue.get("state", "open") == state
        ]
        return (json.dumps(visible).encode(),)

    def _file_issue(
        self,
        args: list[str],
        *,
        stdin: str,
        confirm_http_status: bool,
        retry_from_http_status: bool,
    ) -> str:
        self.assertEqual(
            args, ["api", f"{REPO_API}/issues", "--method", "POST", "--input", "-"]
        )
        body: dict[str, object] = json.loads(stdin)
        self.filed_titles.append(body["title"])
        number = len(self.repo_issues) + 1
        self.assertEqual(body["labels"], [LABEL])
        issue = {"number": number, "body": body["body"], "labels": [{"name": LABEL}]}
        self.repo_issues.append(issue)
        return json.dumps(issue)

    def _run(self, *, file: bool, max_file: int = 10) -> None:
        firebase = CrashlyticsClient(
            "123456789012", APP_ID, lambda: "test-token", transport=self._firebase
        )
        with (
            patch(
                "crashlytics_sweep.github.read_gh_pages",
                side_effect=self._issue_pages,
            ),
            patch("crashlytics_sweep.github.run_gh", side_effect=self._file_issue),
            patch(
                "crashlytics_sweep.github.read_gh",
                side_effect=self._read_gh,
            ),
        ):
            run_sweep(
                firebase,
                GitHubIssues.resolve(REPO),
                APP_ID,
                now=NOW,
                lookback_days=7,
                max_file=max_file,
                file=file,
            )

    def test_dry_run_and_refused_backlog_write_nothing(self) -> None:
        self._run(file=False)
        with self.assertRaisesRegex(SweepError, "Filing cap"):
            self._run(file=True, max_file=0)
        self.assertEqual(self.repo_issues, [])
        self.assertIsNone(self.note)

    def test_next_run_recovers_a_backlink_without_refiling(self) -> None:
        self.reject_note = True
        with self.assertRaisesRegex(
            SweepError, r"add this note.*repositories/12345/issues/1"
        ):
            self._run(file=True)
        self.assertIn(MARKER, str(self.repo_issues[0]["body"]))
        self.assertIsNone(self.note)

        self.reject_note = False
        self.repo_issues[0]["state"] = "closed"
        self.repo_issues[0]["labels"] = [{"name": "Crashlytics-Sweep"}]
        self._run(file=True)
        self.assertEqual(self.filed_titles, ["Crashlytics: ExampleIssue"])
        self.assertEqual(self.note, f"[tracked -> {REPO_API}/issues/1]")

        # An existing backlink is the source of truth on later runs.
        self.repo_issues.clear()
        self._run(file=True)
        self.assertEqual(self.repo_issues, [])

    def test_only_exact_issue_markers_and_destination_notes_suppress_filing(
        self,
    ) -> None:
        self.note = "[tracked -> https://api.github.com/repositories/54321/issues/1]"
        self.repo_issues = [
            {"number": 1, "body": MARKER, "labels": []},
            {"number": 2, "body": f"{MARKER}-longer", "labels": [{"name": LABEL}]},
            {
                "number": 3,
                "body": MARKER,
                "labels": [{"name": LABEL}],
                "pull_request": {},
            },
        ]
        self._run(file=True)
        self.assertEqual(len(self.repo_issues), 4)
        self.assertEqual(self.note, f"[tracked -> {REPO_API}/issues/4]")

    def test_labeled_issue_with_more_than_one_marker_blocks_filing(self) -> None:
        self.repo_issues = [
            {
                "number": 1,
                "body": f"{MARKER}\n{MARKER}-other",
                "labels": [{"name": LABEL}],
            }
        ]
        with self.assertRaisesRegex(SweepError, "ambiguous Crashlytics markers"):
            self._run(file=True)
        self.assertIsNone(self.note)
        self.assertEqual(self.filed_titles, [])
