"""Read Crashlytics reports and notes and write note backlinks over v1alpha."""

import http.client
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from email.message import Message
from typing import IO, override

from .response import SweepError, as_array, as_object, decode

API_ROOT = "https://firebasecrashlytics.googleapis.com/v1alpha"
READ_RETRY_DELAYS_SECONDS = (5, 20, 60)
Transport = Callable[[str, str, bytes | None, dict[str, str]], tuple[int, bytes]]


class TransportError(SweepError):
    """The request failed before a complete response arrived."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    @override
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> None:
        # The Firebase bearer token and OAuth exchange belong to fixed hosts.
        return None


def request(
    method: str, url: str, body: bytes | None, headers: dict[str, str]
) -> tuple[int, bytes]:
    outgoing = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.build_opener(_NoRedirects()).open(
            outgoing, timeout=60
        ) as response:
            return int(response.getcode()), bytes(response.read())
    except urllib.error.HTTPError as exc:
        with exc:
            try:
                return exc.code, exc.read()
            except OSError, http.client.HTTPException:
                # Preserve the HTTP classification if the error body is lost.
                return exc.code, b""
    except (OSError, http.client.HTTPException) as exc:
        raise TransportError(f"connection failed ({type(exc).__name__})") from None
    except ValueError:
        # http.client can quote an invalid Authorization header in its error.
        raise SweepError("HTTP request could not be sent") from None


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
        self, method: str, url: str, operation: str, body: bytes | None = None
    ) -> tuple[int, bytes]:
        headers = {"Authorization": f"Bearer {self._token()}"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        try:
            return self._transport(method, url, body, headers)
        except TransportError as exc:
            raise TransportError(f"{operation}: {exc}") from None

    def _read(self, url: str, operation: str) -> dict[str, object]:
        for delay in (*READ_RETRY_DELAYS_SECONDS, None):
            try:
                status, body = self._call("GET", url, operation)
            except TransportError as exc:
                if delay is None:
                    raise
                failure = str(exc)
            else:
                if status == 200:
                    return as_object(decode(body, operation), operation)
                if status == 401:
                    raise SweepError(
                        f"{operation}: HTTP 401. Run firebase login --reauth."
                    )
                failure = f"{operation}: HTTP {status}"
                if delay is None or (status != 429 and not 500 <= status < 600):
                    raise SweepError(failure)

            print(f"{failure}. Retrying in {delay}s.", file=sys.stderr)
            self._sleep(delay)

        raise AssertionError("read loop must return or raise")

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
        status, _ = self._call(
            "POST",
            f"{self._root}/issues/{issue_id}/notes",
            operation,
            json.dumps({"body": note}).encode(),
        )
        if status not in (200, 201):
            raise SweepError(f"{operation}: HTTP {status}")
