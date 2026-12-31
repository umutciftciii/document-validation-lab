"""Yalıtılmış süreçte çalışır: dosyayı açar, sayfa sayısını bildirir.

Girdi stdin'den gelir, çıktı stdout'a tek satır JSON yazılır. Ortam değişkeni, veritabanı ve depo
bilgisi verilmez. Çağıran `isolation.py`'dir.
"""

from __future__ import annotations

import json
import resource
import struct
import sys
import zlib

from docflow_worker.errors import DocumentError

MAX_PAGES = 10
MAX_PIXELS = 100_000_000
MEMORY_BYTES = 1024**3
CPU_SECONDS = 30
# Boyut bilgisi taşıyan JPEG çerçeve işaretleri; DHT, JPG ve DAC hariç.
JPEG_FRAMES = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def limit_resources() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))


def pdf_pages(content: bytes) -> int:
    import pypdfium2
    import pypdfium2.raw

    try:
        document = pypdfium2.PdfDocument(content)
        count = len(document)
        if count > MAX_PAGES:
            raise DocumentError("PAGE_LIMIT_EXCEEDED")
        for index in range(count):
            document[index].get_size()
    except pypdfium2.PdfiumError as error:
        encrypted = {pypdfium2.raw.FPDF_ERR_PASSWORD, pypdfium2.raw.FPDF_ERR_SECURITY}
        code = "DOCUMENT_ENCRYPTED" if error.err_code in encrypted else "DOCUMENT_REJECTED"
        raise DocumentError(code) from error
    return count


def png_size(content: bytes) -> tuple[int, int]:
    """Parçaların sırasını ve sağlamasını denetler; görüntü verisini açmaz."""
    position, size, data = 8, None, False
    while True:
        length, kind = struct.unpack_from(">I4s", content, position)
        body = content[position + 8 : position + 8 + length]
        (checksum,) = struct.unpack_from(">I", content, position + 8 + length)
        if zlib.crc32(kind + body) != checksum or (size is None) != (kind == b"IHDR"):
            raise ValueError("bozuk parça")
        if kind == b"IHDR":
            size = struct.unpack_from(">II", body)
        data = data or kind == b"IDAT"
        if kind == b"IEND":
            if size is None or not data:
                raise ValueError("görüntü verisi yok")
            return size
        position += 12 + length


def jpeg_size(content: bytes) -> tuple[int, int]:
    position, size = 2, None
    while True:
        marker, kind = content[position], content[position + 1]
        if marker != 0xFF:
            raise ValueError("işaret bekleniyordu")
        if kind == 0xFF:  # dolgu
            position += 1
            continue
        (length,) = struct.unpack_from(">H", content, position + 2)
        if kind in JPEG_FRAMES:
            height, width = struct.unpack_from(">HH", content, position + 5)
            size = (width, height)
        if kind == 0xDA:
            if size is None or content.find(b"\xff\xd9", position + length) < 0:
                raise ValueError("görüntü verisi eksik")
            return size
        position += 2 + length


def image_pages(content: bytes) -> int:
    try:
        size = png_size(content) if content.startswith(b"\x89PNG") else jpeg_size(content)
    except (ValueError, IndexError, struct.error) as error:
        raise DocumentError("DOCUMENT_REJECTED") from error
    if not 0 < size[0] * size[1] <= MAX_PIXELS:
        raise DocumentError("DOCUMENT_REJECTED")
    return 1


def inspect(content: bytes) -> int:
    pages = pdf_pages(content) if content.startswith(b"%PDF-") else image_pages(content)
    if pages < 1:
        raise DocumentError("DOCUMENT_REJECTED")
    return pages


def main() -> None:
    limit_resources()
    try:
        result: dict[str, object] = {"page_count": inspect(sys.stdin.buffer.read())}
    except DocumentError as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "DOCUMENT_REJECTED"}
    print(json.dumps(result))


if __name__ == "__main__":
    main()
