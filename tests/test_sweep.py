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

    def _file_issue(
        self,
        args: list[str],
        *,
        stdin: str,
        confirm_http_status: bool,
        retry_from_http_status: bool,
    ) -> str:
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
                return_value=(json.dumps(self.repo_issues).encode(),),
            ),
            patch("crashlytics_sweep.github.run_gh", side_effect=self._file_issue),
            patch(
                "crashlytics_sweep.github.read_gh",
                return_value='{"name":"crashlytics-sweep"}',
            ),
        ):
            run_sweep(
                firebase,
                GitHubIssues(REPO, REPO_ID, True),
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
        with self.assertRaisesRegex(SweepError, r"add this note.*tracked repo=12345"):
            self._run(file=True)
        self.assertIn(MARKER, str(self.repo_issues[0]["body"]))
        self.assertIsNone(self.note)

        self.reject_note = False
        self.repo_issues[0]["state"] = "closed"
        self._run(file=True)
        self.assertEqual(self.filed_titles, ["Crashlytics: ExampleIssue"])
        self.assertEqual(
            self.note, f"[tracked repo={REPO_ID} -> https://github.com/{REPO}/issues/1]"
        )

        # An existing backlink is the source of truth on later runs.
        self.repo_issues.clear()
        assert self.note is not None
        self.note = self.note.replace(REPO, "octo-org/old-name")
        self._run(file=True)
        self.assertEqual(self.repo_issues, [])

    def test_only_exact_issue_markers_and_destination_notes_suppress_filing(
        self,
    ) -> None:
        self.note = f"[tracked repo=54321 -> https://github.com/{REPO}/issues/1]"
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
        self.assertEqual(
            self.note, f"[tracked repo={REPO_ID} -> https://github.com/{REPO}/issues/4]"
        )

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
