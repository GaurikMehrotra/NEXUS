"""Refuse oversized uploads before they are buffered.

Starlette spools multipart bodies to disk before a handler runs, so the handler's
own size check alone would let a client make the server write an arbitrarily large
temporary file. This ASGI middleware enforces the limit on the raw request body
(Content-Length when present, and the bytes actually received otherwise).
Deployments should also cap request size at the reverse proxy.
"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.errors import problem_response

# Multipart framing and the other form fields add a little to the file itself.
OVERHEAD_BYTES = 256 * 1024


class UploadSizeLimit:
    def __init__(self, app: ASGIApp, *, max_file_bytes: int) -> None:
        self.app = app
        self.limit = max_file_bytes + OVERHEAD_BYTES

    @staticmethod
    def _is_upload(scope: Scope) -> bool:
        if scope["type"] != "http" or scope["method"] != "POST":
            return False
        path: str = scope["path"]
        return path.endswith("/documents") or path.endswith("/versions")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if not self._is_upload(scope):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        declared = headers.get(b"content-length")
        too_large = problem_response(
            413, "The upload is larger than the allowed size.", type_="file-too-large"
        )
        if declared is not None and declared.isdigit() and int(declared) > self.limit:
            await too_large(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.limit:
                    raise _TooLargeError
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _TooLargeError:
            await too_large(scope, receive, send)


class _TooLargeError(Exception):
    pass
