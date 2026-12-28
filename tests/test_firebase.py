import json
import unittest
import urllib.parse
from collections import deque

from crashlytics_sweep.firebase import CrashlyticsClient, TransportError
from crashlytics_sweep.login import FirebaseLogin
from crashlytics_sweep.response import SweepError


class FirebaseTest(unittest.TestCase):
    def setUp(self) -> None:
        self.responses: deque[tuple[int, bytes] | TransportError] = deque()
        self.urls: list[str] = []
        self.delays: list[float] = []
        self.client = CrashlyticsClient(
            "123",
            "1:123:ios:abc",
            lambda: "test-access",
            transport=self._transport,
            sleep=self.delays.append,
        )

    def _transport(
        self, method: str, url: str, body: bytes | None, headers: dict[str, str]
    ) -> tuple[int, bytes]:
        self.urls.append(url)
        result = self.responses.popleft()
        if isinstance(result, TransportError):
            raise result
        return result

    def test_pages_recover_from_busy_and_dropped_requests(self) -> None:
        self.responses.extend(
            [
                (429, b""),
                (200, b'{"groups": [{"id": "first"}], "nextPageToken": "+ /="}'),
                TransportError("connection closed"),
                (200, b'{"groups": [{"id": "second"}]}'),
            ]
        )
        self.assertEqual(
            self.client.top_issues("start", "end"), [{"id": "first"}, {"id": "second"}]
        )
        self.assertEqual(self.delays, [5, 5])
        query = urllib.parse.urlparse(self.urls[-1]).query
        self.assertEqual(urllib.parse.parse_qs(query)["pageToken"], ["+ /="])

    def test_partial_pagination_never_looks_like_a_complete_read(self) -> None:
        self.responses.extend([(200, b'{"nextPageToken": "same"}')] * 2)
        with self.assertRaisesRegex(SweepError, "repeated page token"):
            self.client.list_notes("sample")

    def test_note_write_is_not_reissued_after_a_transient_response(self) -> None:
        self.responses.extend([(503, b""), (200, b"{}")])
        with self.assertRaisesRegex(SweepError, "503"):
            self.client.create_note("sample", "backlink")
        self.assertEqual(len(self.urls), 1)
        self.assertEqual(self.delays, [])

    def test_login_refreshes_via_google_auth_and_reuses_valid_token(self) -> None:
        form: dict[str, list[str]] = {}

        def exchange(
            method: str, url: str, body: bytes | None, headers: dict[str, str]
        ) -> tuple[int, bytes]:
            self.urls.append(url)
            assert body is not None
            form.update(urllib.parse.parse_qs(body.decode()))
            return 200, json.dumps(
                {"access_token": "synthetic", "expires_in": 3600}
            ).encode()

        login = FirebaseLogin("test-refresh", transport=exchange)
        self.assertEqual(login.token(), "synthetic")
        self.assertEqual(login.token(), "synthetic")
        self.assertEqual(len(self.urls), 1)
        self.assertEqual(form["refresh_token"], ["test-refresh"])
