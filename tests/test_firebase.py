import json
import unittest
import urllib.parse
from collections import deque

from google.auth.transport import DEFAULT_RETRYABLE_STATUS_CODES

from crashlytics_sweep.firebase import CrashlyticsClient
from crashlytics_sweep.login import FirebaseLogin
from crashlytics_sweep.response import SweepError
from crashlytics_sweep.transport import TransportError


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

    def test_login_retries_a_dropped_refresh_and_reuses_the_token(self) -> None:
        form: dict[str, list[str]] = {}

        def exchange(
            method: str, url: str, body: bytes | None, headers: dict[str, str]
        ) -> tuple[int, bytes]:
            self.urls.append(url)
            if len(self.urls) == 1:
                raise TransportError("connection closed")
            if len(self.urls) == 2:
                return 502, b"Bad Gateway"
            if len(self.urls) == 3:
                return 400, b'{"error":"temporarily_unavailable"}'
            assert body is not None
            form.update(urllib.parse.parse_qs(body.decode()))
            return 200, json.dumps(
                {"access_token": "synthetic", "expires_in": 3600}
            ).encode()

        login = FirebaseLogin(
            "test-refresh", transport=exchange, sleep=self.delays.append
        )
        self.assertEqual(login.token(), "synthetic")
        self.assertEqual(login.token(), "synthetic")
        self.assertEqual(len(self.urls), 4)
        self.assertEqual(self.delays, [5, 20, 60])
        self.assertEqual(form["refresh_token"], ["test-refresh"])

    def test_login_does_not_restart_a_spent_budget_for_an_oauth_error(self) -> None:
        self.responses.extend(
            [
                TransportError("connection closed"),
                (502, b"Bad Gateway"),
                (429, b"Too Many Requests"),
                (
                    400,
                    b'{"error":"temporarily_unavailable","error_description":"test-refresh"}',
                ),
                (200, b'{"access_token":"synthetic","expires_in":3600}'),
            ]
        )
        login = FirebaseLogin(
            "test-refresh", transport=self._transport, sleep=self.delays.append
        )

        with self.assertRaises(SweepError) as failure:
            login.token()

        self.assertEqual(str(failure.exception), "Firebase login exchange: HTTP 400")
        self.assertEqual(len(self.urls), 4)
        self.assertEqual(self.delays, [5, 20, 60])

    def test_login_exhausts_one_budget_for_each_google_auth_retry_case(self) -> None:
        responses = [(int(status), b"") for status in DEFAULT_RETRYABLE_STATUS_CODES]
        # Google Auth checks either field, even on OAuth responses that arrive
        # with a non-200 success-range status.
        responses.extend(
            [
                (400, b'{"error":"internal_failure"}'),
                (400, b'{"error_description":"server_error"}'),
                (201, b'{"error":"temporarily_unavailable"}'),
            ]
        )

        for status, body in responses:
            with self.subTest(status=status, body=body):
                self.responses = deque([(status, body)] * 4)
                self.urls.clear()
                self.delays.clear()
                login = FirebaseLogin(
                    "test-refresh", transport=self._transport, sleep=self.delays.append
                )

                with self.assertRaisesRegex(SweepError, f"HTTP {status}"):
                    login.token()

                self.assertEqual(len(self.urls), 4)
                self.assertEqual(self.delays, [5, 20, 60])

    def test_login_recovers_from_an_empty_http_408(self) -> None:
        self.responses.extend(
            [(408, b""), (200, b'{"access_token":"synthetic","expires_in":3600}')]
        )
        login = FirebaseLogin(
            "test-refresh", transport=self._transport, sleep=self.delays.append
        )

        self.assertEqual(login.token(), "synthetic")
        self.assertEqual(len(self.urls), 2)
        self.assertEqual(self.delays, [5])
