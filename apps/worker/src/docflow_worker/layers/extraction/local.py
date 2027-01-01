"""Yerel çıkarıcı: soruyu iç ağdaki model servisine sorar, yanıtı belgeye bağlar.

Servis düz metin alır ve metin verir; yanıtı güvenilmeyen veridir. İçindeki hiçbir değer belgede
bulunmadan sonuca girmez.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Any

from docflow_contracts.layers import ExtractionInvalid, LayerUnavailable
from docflow_contracts.types import DocumentSchema, DocumentText, Extraction

from docflow_worker.layers.extraction.hybrid import assemble, prompt_text
from docflow_worker.layers.extraction.nuextract import request

ANSWER_TOKENS = 4000
SECONDS = 420


class LocalExtractor:
    version = "nuextract3-q4-hybrid-2"

    def __init__(self, url: str, seconds: float = SECONDS) -> None:
        self._url = f"{url.rstrip('/')}/v1/chat/completions"
        self._seconds = seconds
        # İç servis; ortamdaki vekil ayarı kullanılmaz.
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open

    def extract(self, text: DocumentText, schema: DocumentSchema) -> Extraction:
        if text.is_empty:
            return assemble({}, text, schema)
        document = [{"type": "text", "text": prompt_text(text, schema)}]
        return assemble(self._ask(request(document, schema)), text, schema)

    def _ask(self, body: dict[str, Any]) -> dict[str, Any]:
        settings = {"temperature": 0, "max_tokens": ANSWER_TOKENS, "cache_prompt": False}
        call = urllib.request.Request(  # noqa: S310 - adres ayardan gelir
            self._url, json.dumps(body | settings).encode(), {"Content-Type": "application/json"}
        )
        try:
            with self._open(call, timeout=self._seconds) as reply:
                choice = json.load(reply)["choices"][0]
        except urllib.error.HTTPError as error:
            if error.code == 400:  # metin modelin sınırını aşıyor
                raise ExtractionInvalid("model soruyu kabul etmedi") from error
            raise LayerUnavailable("model servisi hata verdi") from error
        except (OSError, http.client.HTTPException) as error:
            raise LayerUnavailable("model servisine ulaşılamadı") from error
        if choice["finish_reason"] != "stop":
            raise ExtractionInvalid("yanıt yarım kaldı")
        try:
            answer = json.loads(choice["message"]["content"])
        except ValueError as error:
            raise ExtractionInvalid("yanıt JSON değil") from error
        if not isinstance(answer, dict):
            raise ExtractionInvalid("yanıt JSON nesnesi değil")
        return answer
