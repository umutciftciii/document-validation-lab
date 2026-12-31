"""Yalıtılmış süreç: bozuk belge, süre, bellek ve çökme. Veritabanı gerekmez."""

from __future__ import annotations

import io
import os
import sys
import time
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

import pytest
from docflow_worker import isolation
from docflow_worker.errors import DocumentError
from docflow_worker.isolation import INSPECT, IsolatedProcessKilled, run_isolated
from PIL import Image
from reportlab.pdfgen.canvas import Canvas


def isolated(content: bytes, command: tuple[str, ...] = INSPECT, timeout: float = 20) -> Any:
    with TemporaryFile() as file:
        file.write(content)
        return run_isolated(command, file, timeout)


def code(content: bytes) -> str:
    with pytest.raises(DocumentError) as caught:
        isolated(content)
    return caught.value.code


def script(source: str) -> tuple[str, ...]:
    return (sys.executable, "-I", "-c", source)


def pdf(pages: int = 1, **options: Any) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, **options)
    for page in range(pages):
        canvas.drawString(72, 72, f"sentetik {page}")
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def picture(kind: str) -> bytes:
    buffer = io.BytesIO()
    Image.effect_noise((64, 48), 50).save(buffer, kind)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("content", "pages"),
    [
        (pdf(), 1),
        (pdf(10), 10),
        (picture("PNG"), 1),
        (picture("JPEG"), 1),
    ],
    ids=["pdf-1", "pdf-10", "png", "jpeg"],
)
def test_page_count(content: bytes, pages: int) -> None:
    assert isolated(content) == {"page_count": pages}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (pdf(11), "PAGE_LIMIT_EXCEEDED"),
        (pdf(encrypt="parola"), "DOCUMENT_ENCRYPTED"),
        (b"%PDF-1.7\n%%EOF\n", "DOCUMENT_REJECTED"),
        (b"%PDF-1.7\n" + os.urandom(5000), "DOCUMENT_REJECTED"),
        (pdf()[:300], "DOCUMENT_REJECTED"),
        (picture("PNG")[:-20], "DOCUMENT_REJECTED"),
        (picture("PNG").replace(b"IDAT", b"IDAX", 1), "DOCUMENT_REJECTED"),
        (picture("JPEG")[:-20], "DOCUMENT_REJECTED"),
        (b"\xff\xd8\xff\xe0" + bytes(32), "DOCUMENT_REJECTED"),
        (b"\xff\xd8\xff" + b"\xff" * 1000, "DOCUMENT_REJECTED"),
    ],
    ids=[
        "11-sayfa",
        "sifreli",
        "bos-pdf",
        "rastgele-pdf",
        "kesik-pdf",
        "kesik-png",
        "bozuk-png",
        "kesik-jpeg",
        "bos-jpeg",
        "dolgu-jpeg",
    ],
)
def test_bad_documents(content: bytes, expected: str) -> None:
    assert code(content) == expected


def test_huge_image_is_rejected_without_decoding() -> None:
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        checksum = struct.pack(">I", zlib.crc32(kind + body))
        return struct.pack(">I", len(body)) + kind + body + checksum

    header = struct.pack(">IIBBBBB", 50_000, 50_000, 8, 2, 0, 0, 0)
    bomb = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")
    assert code(bomb) == "DOCUMENT_REJECTED"


def test_native_code_is_killed_at_the_limit() -> None:
    started = time.monotonic()
    with pytest.raises(DocumentError, match="PROCESSING_TIMEOUT"):
        isolated(b"x", script("import time; time.sleep(30)"), timeout=0.5)
    assert time.monotonic() - started < 5


def test_crash_and_nonsense_reject_the_document() -> None:
    for source in (
        "import ctypes; ctypes.string_at(0)",
        "raise SystemExit(3)",
        "print('x')",
        "print([])",
        "print('1' * 100_000)",
    ):
        with pytest.raises(DocumentError, match="DOCUMENT_REJECTED"):
            isolated(b"x", script(source))


def test_external_kill_is_not_the_documents_fault() -> None:
    with pytest.raises(IsolatedProcessKilled):
        isolated(b"x", script("import os; os.kill(os.getpid(), 9)"))


def test_child_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOCFLOW_DATABASE_URL", "gizli")
    source = "import json, os; print(json.dumps({'env': dict(os.environ), 'fds': os.listdir('/proc/self/fd')}))"  # noqa: E501
    result = isolated(b"x", script(source))
    assert "DOCFLOW_DATABASE_URL" not in result["env"]
    assert len(result["fds"]) <= 4  # stdin, stdout, stderr ve dizinin kendisi


def test_memory_is_limited() -> None:
    """Süreç açma yasağı root'a uygulanmaz; onu test_processing.py imajın içinde sınar."""
    source = (
        "from docflow_worker.inspect_file import limit_resources\n"
        "limit_resources()\n"
        "try:\n"
        "    bytearray(2 * 1024**3); print('{}')\n"
        "except MemoryError:\n"
        '    print(\'{"error": "MEMORY"}\')\n'
    )
    with pytest.raises(DocumentError, match="MEMORY"):
        isolated(b"x", script(source))


def test_only_the_child_opens_documents() -> None:
    """PDFium worker sürecine yüklenmez."""
    package = Path(isolation.__file__).parent
    users = {p.name for p in package.glob("*.py") if "import pypdfium2" in p.read_text("utf-8")}
    assert users == {"inspect_file.py"}
