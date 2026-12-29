"""Read Crashlytics reports and notes and write note backlinks over v1alpha."""

import json
import time
import urllib.parse
from collections.abc import Callable

from .response import SweepError, as_array, as_object, decode
from .transport import Transport, TransportError, request, retry_request

API_ROOT = "https://firebasecrashlytics.googleapis.com/v1alpha"


class CrashlyticsClient:
    def __init__(
        self,
        project_number: str,
        app_id: str,
        token: Callable[[], str],
        *,
        transport: Transport = request,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._root = f"{API_ROOT}/projects/{project_number}/apps/{app_id}"
        self._token = token
        self._transport = transport
        self._sleep = sleep

    def _call(
        self, method: str, url: str, body: bytes | None = None
    ) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {self._token()}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        return self._transport(method, url, body, headers)

    def _read(self, url: str, operation: str) -> dict[str, object]:
        status, body = retry_request(
            lambda: self._call("GET", url), operation, self._sleep
        )
        if status == 401:
            raise SweepError(f"{operation}: HTTP 401. Run firebase login --reauth.")
        if status != 200:
            raise SweepError(f"{operation}: HTTP {status}")
        return as_object(decode(body, operation), operation)

    def _pages(
        self, path: str, params: dict[str, str], field: str
    ) -> list[dict[str, object]]:
        operation = f"Read Crashlytics {field}"
        seen: set[str] = set()
        records: list[dict[str, object]] = []
        while True:
            url = f"{self._root}/{path}?{urllib.parse.urlencode(params)}"
            page = self._read(url, operation)
            # Protobuf JSON omits the repeated field when a page is empty.
            records.extend(
                as_object(record, field)
                for record in as_array(page.get(field, []), field)
            )
            token = page.get("nextPageToken", "")
            if not isinstance(token, str) or token in seen:
                raise SweepError(f"{operation}: invalid or repeated page token")
            if not token:
                return records
            seen.add(token)
            params["pageToken"] = token

    def top_issues(self, start: str, end: str) -> list[dict[str, object]]:
        return self._pages(
            "reports/topIssues",
            {
                "filter.interval.startTime": start,
                "filter.interval.endTime": end,
                "pageSize": "100",
            },
            "groups",
        )

    def list_notes(self, issue_id: str) -> list[dict[str, object]]:
        return self._pages(f"issues/{issue_id}/notes", {"pageSize": "100"}, "notes")

    def create_note(self, issue_id: str, note: str) -> None:
        # A timeout can follow a successful write. The next sweep reads back
        # the note before deciding whether it still needs to write.
        operation = f"Create Crashlytics backlink for {issue_id}"
        try:
            status, _ = self._call(
                "POST",
                f"{self._root}/issues/{issue_id}/notes",
                json.dumps({"body": note}).encode(),
            )
        except TransportError as exc:
            raise SweepError(f"{operation}: {exc}") from None
        if status not in (200, 201):
            raise SweepError(f"{operation}: HTTP {status}")
