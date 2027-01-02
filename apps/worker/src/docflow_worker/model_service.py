"""İç ağdaki model servisine soru sorar. Yanıt güvenilmeyen veridir; anlamını soran katman bilir."""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Any

from docflow_contracts.layers import LayerUnavailable

SECONDS = 420


class AnswerInvalid(Exception):
    """Servis çalışıyor, ama bu soruya kullanılabilir bir yanıt vermedi."""


def request(document: list[dict[str, Any]], template: dict[str, Any]) -> dict[str, Any]:
    """NuExtract3 soruyu sohbet şablonunun ayarında, JSON şablonu olarak alır."""
    return {
        "messages": [{"role": "user", "content": document}],
        "chat_template_kwargs": {
            "template": json.dumps(template, indent=4),
            "enable_thinking": False,
        },
    }


class ModelService:
    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._url = url.rstrip("/")
        self._seconds = seconds
        # İç servis; ortamdaki vekil ayarı kullanılmaz.
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def ask(self, document: str, template: dict[str, Any], answer_tokens: int) -> dict[str, Any]:
        settings = {"temperature": 0, "max_tokens": answer_tokens, "cache_prompt": False}
        body = request([{"type": "text", "text": document}], template) | settings
        choice = self._send("/v1/chat/completions", body)["choices"][0]
        return parsed(choice["message"]["content"], choice["finish_reason"] == "stop")

    def complete(self, prompt: str, answer_tokens: int) -> dict[str, Any]:
        """Hazır yazılmış soru. Sohbet ucu, örnekli soruyu kabul etmez."""
        settings = {"temperature": 0, "n_predict": answer_tokens, "cache_prompt": False}
        reply = self._send("/completion", {"prompt": prompt} | settings)
        return parsed(reply["content"], reply["stop_type"] == "eos")

    def _send(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        call = urllib.request.Request(  # noqa: S310 - adres ayardan gelir
            self._url + path, json.dumps(body).encode(), {"Content-Type": "application/json"}
        )
        try:
            with self._open(call, timeout=self._seconds) as reply:
                answer: dict[str, Any] = json.load(reply)
        except urllib.error.HTTPError as error:
            if error.code == 400:  # metin modelin sınırını aşıyor
                raise AnswerInvalid("model soruyu kabul etmedi") from error
            raise LayerUnavailable("model servisi hata verdi") from error
        except (OSError, http.client.HTTPException) as error:
            raise LayerUnavailable("model servisine ulaşılamadı") from error
        return answer


def parsed(content: str, finished: bool) -> dict[str, Any]:
    if not finished:
        raise AnswerInvalid("yanıt yarım kaldı")
    try:
        answer = json.loads(content)
    except ValueError as error:
        raise AnswerInvalid("yanıt JSON değil") from error
    if not isinstance(answer, dict):
        raise AnswerInvalid("yanıt JSON nesnesi değil")
    return answer
