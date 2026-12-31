"""Güvenilmeyen dosyayı açan kodu ayrı süreçte, süre sınırıyla çalıştırır.

Süre sınırı süreci öldürerek uygulanır, çünkü PDFium gibi C kodu başka türlü kesilemez (ADR-008).
Çocuk süreç gizli bilgi taşımayan bir ortamla başlar.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Sequence
from typing import Any, BinaryIO

from docflow_worker.errors import DocumentError

INSPECT = (sys.executable, "-I", "-m", "docflow_worker.inspect_file")
MAX_HEADER_BYTES = 64 * 1024


class IsolatedProcessKilled(Exception):
    """Süreç dışarıdan öldürüldü (ör. bellek yetmedi); belge suçlu olmayabilir."""


def run_isolated(
    command: Sequence[str], file: BinaryIO, output: BinaryIO, timeout: float
) -> dict[str, Any]:
    """`output` geçici dosyadır: ilk satırı JSON'dur, konumu ondan sonraki veride bırakılır.

    Boyutunu çocuğun `RLIMIT_FSIZE` sınırı belirler; çıktı worker belleğine toplanmaz.
    """
    file.seek(0)
    with subprocess.Popen(  # noqa: S603
        command,
        stdin=file,
        stdout=output,
        stderr=subprocess.DEVNULL,
        env={"LANG": "C.UTF-8"},
        cwd="/",
        start_new_session=True,
    ) as process:
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            raise DocumentError("PROCESSING_TIMEOUT") from None
        finally:
            # Süreç grubu tümüyle ölür; dosya hiçbir durumda açık kalmaz.
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
    if process.returncode == -signal.SIGKILL:
        raise IsolatedProcessKilled
    if process.returncode == -signal.SIGXCPU:
        raise DocumentError("PROCESSING_TIMEOUT")
    if process.returncode != 0:
        raise DocumentError("DOCUMENT_REJECTED")  # ayrıştırıcı çöktü veya çıktı sınırı aşıldı
    output.seek(0)
    try:
        result = json.loads(output.readline(MAX_HEADER_BYTES))
    except ValueError as error:
        raise DocumentError("DOCUMENT_REJECTED") from error
    if not isinstance(result, dict):
        raise DocumentError("DOCUMENT_REJECTED")
    if "error" in result:
        raise DocumentError(str(result["error"]))
    return result
