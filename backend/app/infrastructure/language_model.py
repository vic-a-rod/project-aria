import json
from http.client import HTTPConnection, HTTPException

from app.application.language_models import (
    LanguageModelContractError,
    LanguageModelDescriptor,
    LanguageModelProviderKind,
    LanguageModelRequest,
    LanguageModelResponse,
    LanguageModelUnavailableError,
)


class LlamaCppLanguageModelAdapter:
    """Send bounded requests to a llama-server on this device."""

    def __init__(self, model: str, port: int) -> None:
        self._descriptor = LanguageModelDescriptor(
            "llama.cpp", model, LanguageModelProviderKind.LOCAL
        )
        self._port = port

    @property
    def descriptor(self) -> LanguageModelDescriptor:
        return self._descriptor

    def generate(self, request: LanguageModelRequest) -> LanguageModelResponse:
        payload = {
            "model": self.descriptor.model,
            "messages": [
                {"role": "system", "content": request.system_instruction},
                {"role": "user", "content": request.user_text},
            ],
            "response_format": {"type": "json_object"},
            "temperature": 0,
            "max_tokens": 256,
            "stream": False,
        }
        if request.response_schema is not None:
            payload["response_format"] = {"type": "json_schema", "schema": request.response_schema}
        connection = HTTPConnection("127.0.0.1", self._port, timeout=90)
        try:
            connection.request(
                "POST", "/v1/chat/completions", json.dumps(payload),
                {"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            if response.status != 200:
                raise LanguageModelUnavailableError("local model could not serve the request")
            raw = response.read(65_537)
        except (OSError, HTTPException) as error:
            raise LanguageModelUnavailableError("local model is unreachable") from error
        finally:
            connection.close()

        if len(raw) > 65_536:
            raise LanguageModelContractError("local model response exceeded the HTTP limit")
        try:
            content = json.loads(raw)["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LanguageModelContractError("local model returned an invalid response") from error
        if not isinstance(content, str):
            raise LanguageModelContractError("local model response content must be text")
        return LanguageModelResponse(correlation_id=request.correlation_id, content=content)


class DisabledLanguageModelAdapter:
    """Default local adapter that keeps Aria usable without any model service."""

    @property
    def descriptor(self) -> LanguageModelDescriptor:
        return LanguageModelDescriptor(
            provider="disabled",
            model="none",
            kind=LanguageModelProviderKind.DISABLED,
        )

    def generate(self, request: LanguageModelRequest) -> LanguageModelResponse:
        raise LanguageModelUnavailableError(
            "natural-language interpretation is unavailable because no model is configured"
        )
