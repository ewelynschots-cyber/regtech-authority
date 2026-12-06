"""Teto global do corpo das requisições.

Rotas JSON leem o corpo inteiro na memória antes de validar; sem teto, um envio enorme consome a
memória do servidor. O limite vale para Content-Length declarado e também para envios em partes
(chunked), contando os bytes recebidos. Limites específicos de cada rota continuam valendo.
"""
import json
import os

from starlette.exceptions import HTTPException

DEFAULT_MAX_BYTES = 21 * 1024 * 1024  # PDFs têm teto de 20 MiB; o restante cabe com folga.


def max_request_bytes():
    value = int(os.getenv("PLATFORM_MAX_REQUEST_BYTES", DEFAULT_MAX_BYTES))
    if value < 1024:
        raise RuntimeError("PLATFORM_MAX_REQUEST_BYTES deve ser de pelo menos 1024 bytes.")
    return value


MESSAGE = "Requisição maior que o limite permitido."


class BodyTooLarge(HTTPException):
    """HTTPException para que o FastAPI responda 413 em vez de tratar como corpo inválido (400)."""

    def __init__(self):
        super().__init__(413, MESSAGE)


class RequestSizeLimit:
    def __init__(self, app, max_bytes=None):
        self.app = app
        self.max_bytes = max_bytes or max_request_bytes()

    async def _reject(self, send):
        body = json.dumps({"detail": MESSAGE}, ensure_ascii=False).encode()
        await send({"type": "http.response.start", "status": 413, "headers": [
            (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"), (b"x-content-type-options", b"nosniff")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        for name, value in scope.get("headers", []):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = self.max_bytes + 1
                if declared > self.max_bytes:
                    return await self._reject(send)
        received = 0
        started = False

        async def counted_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise BodyTooLarge()
            return message

        async def tracked_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted_receive, tracked_send)
        except BodyTooLarge:
            if not started:
                await self._reject(send)
