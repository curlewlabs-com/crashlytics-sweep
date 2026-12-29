"""Send HTTP requests to fixed Firebase hosts and retry idempotent calls."""

import http.client
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from email.message import Message
from typing import IO, override

from .response import SweepError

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


def retry_request(
    attempt: Callable[[], tuple[int, bytes]],
    operation: str,
    sleep: Callable[[float], None],
    *,
    retry_response: Callable[[int, bytes], bool] | None = None,
) -> tuple[int, bytes]:
    for delay in (*READ_RETRY_DELAYS_SECONDS, None):
        try:
            status, body = attempt()
        except TransportError as exc:
            failure = f"{operation}: {exc}"
        else:
            if (
                status != 429
                and not 500 <= status < 600
                and (retry_response is None or not retry_response(status, body))
            ):
                return status, body
            failure = f"{operation}: HTTP {status}"

        if delay is None:
            raise SweepError(failure)
        print(f"{failure}. Retrying in {delay}s.", file=sys.stderr)
        sleep(delay)

    raise AssertionError("retry must return or raise")
