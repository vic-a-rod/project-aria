import json
import re
from contextlib import suppress
from http.client import HTTPConnection, HTTPException, HTTPResponse
from math import isfinite
from socket import SHUT_RDWR
from threading import Lock, Timer
from time import monotonic

from app.application.language_models import (
    LanguageModelContractError,
    LanguageModelDescriptor,
    LanguageModelProviderKind,
    LanguageModelRequest,
    LanguageModelResponse,
    LanguageModelUnavailableError,
)

_LOOPBACK = "127.0.0.1"
_PORT = 11434
_MAX_RESPONSE_BYTES = 65_536


class OllamaLanguageModelAdapter:
    """Talk to a cloud-disabled Ollama process on this machine."""

    def __init__(self, *, model: str, timeout: float) -> None:
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*:[a-zA-Z0-9][a-zA-Z0-9_.-]*", model)
            or len(model) > 200
            or "cloud" in model.casefold()
        ):
            raise ValueError("choose an explicitly tagged local Ollama model")
        if not isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("Ollama timeout must be between 0 and 60 seconds")
        self._model = model
        self._timeout = timeout
        self._busy = Lock()

    @property
    def descriptor(self) -> LanguageModelDescriptor:
        return LanguageModelDescriptor("ollama", self._model, LanguageModelProviderKind.LOCAL)

    def generate(self, request: LanguageModelRequest) -> LanguageModelResponse:
        if request.output_schema is None or request.context:
            raise LanguageModelContractError("Ollama requires a schema and current request only")
        if not self._busy.acquire(blocking=False):
            raise LanguageModelUnavailableError("Ollama is busy")
        try:
            deadline = monotonic() + self._timeout
            status = self._request("GET", "/api/status", deadline)
            cloud = status.get("cloud")
            if not isinstance(cloud, dict) or cloud.get("disabled") is not True:
                raise LanguageModelUnavailableError("Ollama must be in local-only mode")
            manifest = self._request("POST", "/api/show", deadline, {"model": self._model})
            if (
                not isinstance(manifest.get("details"), dict)
                or not manifest["details"]
                or manifest.get("remote_host")
                or manifest.get("remote_model")
            ):
                raise LanguageModelUnavailableError("Ollama must have the selected model locally")
            response = self._request(
                "POST", "/api/chat", deadline,
                {
                    "model": self._model,
                    "messages": [
                        {"role": "system", "content": request.system_instruction},
                        {"role": "user", "content": request.user_text},
                    ],
                    "format": request.output_schema,
                    "stream": False,
                    "keep_alive": 0,
                    "options": {"num_ctx": 4096, "num_predict": 384, "temperature": 0},
                },
            )
        finally:
            self._busy.release()

        message = response.get("message")
        if (
            response.get("done") is not True
            or response.get("done_reason") == "length"
            or response.get("model") != self._model
            or response.get("remote_host")
            or response.get("remote_model")
            or not isinstance(message, dict)
            or message.get("role") != "assistant"
            or message.get("tool_calls")
            or not isinstance(message.get("content"), str)
        ):
            raise LanguageModelContractError("Ollama did not return a complete local draft")
        return LanguageModelResponse(request.correlation_id, message["content"])

    @staticmethod
    def _request(
        method: str, path: str, deadline: float, body: dict | None = None
    ) -> dict:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise LanguageModelUnavailableError("Ollama request timed out")
        # A direct HTTPConnection never consults proxy settings or follows redirects.
        connection = HTTPConnection(_LOOPBACK, _PORT, timeout=remaining)
        timer = None
        try:
            connection.connect()
            sock = connection.sock
            if sock is None or deadline <= monotonic():
                raise LanguageModelUnavailableError("Ollama request timed out")

            def interrupt() -> None:
                with suppress(OSError):
                    sock.shutdown(SHUT_RDWR)

            # Bound the entire request even if the server dribbles response bytes.
            timer = Timer(max(0, deadline - monotonic()), interrupt)
            timer.daemon = True
            timer.start()
            headers = {"Accept": "application/json"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            connection.request(
                method, path, body=json.dumps(body) if body is not None else None, headers=headers
            )
            result = _read_response(connection.getresponse())
            if monotonic() >= deadline:
                raise LanguageModelUnavailableError("Ollama request timed out")
            return result
        except (OSError, HTTPException):
            raise LanguageModelUnavailableError("Ollama did not respond in time") from None
        finally:
            if timer is not None:
                timer.cancel()
            connection.close()


def _read_response(response: HTTPResponse) -> dict:
    with response:
        if response.status != 200:
            raise LanguageModelUnavailableError("Ollama did not accept the local request")
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_RESPONSE_BYTES:
        raise LanguageModelContractError("Ollama response exceeds the byte limit")
    try:
        result = json.loads(raw)
    except (ValueError, RecursionError):
        raise LanguageModelContractError("Ollama response is not a JSON object") from None
    if not isinstance(result, dict):
        raise LanguageModelContractError("Ollama response is not a JSON object")
    return result
