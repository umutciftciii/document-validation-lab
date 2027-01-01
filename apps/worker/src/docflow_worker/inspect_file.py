"""Yalıtılmış süreçte çalışır: dosyayı açar, her sayfanın PNG görüntüsünü üretir.

Girdi stdin'den gelir. stdout'a önce tek satır JSON (`pages`: görüntülerin bayt uzunlukları), sonra
görüntüler art arda yazılır. Ortam değişkeni, veritabanı ve depo
bilgisi verilmez. Çağıran `isolation.py`'dir.
"""

from __future__ import annotations

import io
import json
import math
import resource
import struct
import sys
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from docflow_worker.errors import DocumentError
from docflow_worker.sandbox import seal

MAX_PAGES = 10
MAX_PIXELS = 100_000_000
MEMORY_BYTES = 1024**3
CPU_SECONDS = 30
# Ham hali sayfa başına en çok 7,7 MB; PNG belgesi olduğu gibi (15 MB) geçer.
OUTPUT_BYTES = 96 * 1024**2
# Uzun kenar: A4'te yaklaşık 137 dpi. Küçük yazı okunur, 10 sayfa sınırın içinde kalır.
PREVIEW_PIXELS = 1600
# Boyut bilgisi taşıyan JPEG çerçeve işaretleri; DHT, JPG ve DAC hariç.
# Görüntüyü oluşturan parçalar. Diğerleri (EXIF, metin, renk profili, animasyon) atılır.
PNG_CHUNKS = {b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"IDAT", b"IEND"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# EXIF yönü → saat yönünde dönüş. Aynalı yönler kamerada oluşmaz.
EXIF_ROTATIONS = {3: 180, 6: 90, 8: 270}
JPEG_FRAMES = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def limit_resources(
    memory: int = MEMORY_BYTES, cpu_seconds: int = CPU_SECONDS, processes: int | None = 0
) -> None:
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))
    resource.setrlimit(resource.RLIMIT_FSIZE, (OUTPUT_BYTES, OUTPUT_BYTES))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if processes is not None:
        resource.setrlimit(resource.RLIMIT_NPROC, (processes, processes))


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def render(page: Any, scale: float) -> bytes:
    bitmap = page.render(scale=scale, rev_byteorder=True)
    channels = {"BGR": 3, "BGRx": 4, "BGRA": 4, "L": 1, "RGB": 3, "RGBx": 4, "RGBA": 4}
    count = channels[bitmap.mode]
    data = memoryview(bitmap.buffer).cast("B")
    rows = io.BytesIO()
    for y in range(bitmap.height):
        rows.write(b"\0")  # filtresiz satır
        rows.write(data[y * bitmap.stride : y * bitmap.stride + bitmap.width * count])
    color = {1: 0, 3: 2, 4: 6}[count]
    header = struct.pack(">IIBBBBB", bitmap.width, bitmap.height, 8, color, 0, 0, 0)
    pixels = zlib.compress(rows.getbuffer(), 6)
    return PNG_SIGNATURE + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


@contextmanager
def pdf_errors() -> Iterator[None]:
    """PDFium hatasını kullanıcıya gösterilen koda çevirir."""
    import pypdfium2
    import pypdfium2.raw

    try:
        yield
    except pypdfium2.PdfiumError as error:
        encrypted = {pypdfium2.raw.FPDF_ERR_PASSWORD, pypdfium2.raw.FPDF_ERR_SECURITY}
        code = "DOCUMENT_ENCRYPTED" if error.err_code in encrypted else "DOCUMENT_REJECTED"
        raise DocumentError(code) from error


def pdf_pages(content: bytes) -> list[bytes]:
    import pypdfium2

    with pdf_errors():
        document = pypdfium2.PdfDocument(content)
        if len(document) > MAX_PAGES:
            raise DocumentError("PAGE_LIMIT_EXCEEDED")
        document.init_forms()  # doldurulmuş form alanları da görünsün
        pages = []
        for index in range(len(document)):
            page = document[index]
            longest = max(page.get_size())
            if not 0 < longest < math.inf:
                raise DocumentError("DOCUMENT_REJECTED")
            pages.append(render(page, PREVIEW_PIXELS / longest))
            page.close()
    return pages


def png_page(content: bytes) -> bytes:
    """Piksel verisine dokunmadan gereksiz parçaları atar; görüntü çözülmez."""
    position, clean = len(PNG_SIGNATURE), [PNG_SIGNATURE]
    while position < len(content):
        length, kind = struct.unpack_from(">I4s", content, position)
        if kind in PNG_CHUNKS:
            clean.append(content[position : position + 12 + length])
        if kind == b"IEND":
            break
        position += 12 + length
    return b"".join(clean)


def jpeg_page(content: bytes, size: tuple[int, int]) -> bytes:
    """JPEG'i tek sayfalık bir PDF'e koyup çizer; ayrı bir görüntü kitaplığı gerekmez."""
    import pypdfium2

    try:
        document = pypdfium2.PdfDocument.new()
        image = pypdfium2.PdfImage.new(document)
        image.load_jpeg(io.BytesIO(content), inline=True)
        image.set_matrix(pypdfium2.PdfMatrix().scale(*size))
        page = document.new_page(*size)
        page.insert_obj(image)
        page.gen_content()
        page.set_rotation(EXIF_ROTATIONS.get(exif_orientation(content), 0))
        return render(page, min(1, PREVIEW_PIXELS / max(size)))
    except pypdfium2.PdfiumError as error:
        raise DocumentError("DOCUMENT_REJECTED") from error


def exif_orientation(content: bytes) -> int:
    """Telefon fotoğrafı yan kaydedilip yönü EXIF ile bildirilir. Okunamazsa 1 (düz)."""
    start = content.find(b"Exif\0\0", 0, 64 * 1024) + 6
    if start < 6:
        return 1
    order = {b"II": "<", b"MM": ">"}.get(content[start : start + 2])
    if order is None:
        return 1
    try:
        (directory,) = struct.unpack_from(f"{order}I", content, start + 4)
        (count,) = struct.unpack_from(f"{order}H", content, start + directory)
        for index in range(count):
            entry = start + directory + 2 + index * 12
            tag, _, _, value = struct.unpack_from(f"{order}HHIH", content, entry)
            if tag == 0x0112:
                return int(value)
    except struct.error:
        pass
    return 1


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


def image_page(content: bytes) -> bytes:
    png = content.startswith(PNG_SIGNATURE)
    try:
        size = png_size(content) if png else jpeg_size(content)
    except (ValueError, IndexError, struct.error) as error:
        raise DocumentError("DOCUMENT_REJECTED") from error
    if not 0 < size[0] * size[1] <= MAX_PIXELS:
        raise DocumentError("DOCUMENT_REJECTED")
    return png_page(content) if png else jpeg_page(content, size)


def inspect(content: bytes) -> list[bytes]:
    pages = pdf_pages(content) if content.startswith(b"%PDF-") else [image_page(content)]
    if not pages:
        raise DocumentError("DOCUMENT_REJECTED")
    return pages


def main() -> None:
    import pypdfium2.raw  # noqa: F401  kitaplık kapanmadan yüklenir

    limit_resources()
    seal()
    pages: list[bytes] = []
    result: dict[str, object]
    try:
        pages = inspect(sys.stdin.buffer.read())
        result = {"pages": [len(page) for page in pages]}
    except DocumentError as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "DOCUMENT_REJECTED"}
    sys.stdout.buffer.write(json.dumps(result).encode() + b"\n")
    for page in pages:
        sys.stdout.buffer.write(page)


if __name__ == "__main__":
    main()
