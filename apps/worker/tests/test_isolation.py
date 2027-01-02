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
from docflow_worker import isolation, sandbox
from docflow_worker.errors import DocumentError
from docflow_worker.isolation import INSPECT, IsolatedProcessKilled, run_isolated
from PIL import Image
from reportlab.pdfgen.canvas import Canvas


def isolated(content: bytes, command: tuple[str, ...] = INSPECT, timeout: float = 20) -> Any:
    with TemporaryFile() as file, TemporaryFile() as output:
        file.write(content)
        return run_isolated(command, file, output, timeout)


def pages(content: bytes) -> list[Image.Image]:
    with TemporaryFile() as file, TemporaryFile() as output:
        file.write(content)
        sizes = run_isolated(INSPECT, file, output, 20)["pages"]
        images: list[Image.Image] = [
            Image.open(io.BytesIO(output.read(size)), formats=["PNG"]) for size in sizes
        ]
        assert output.read() == b""
    for image in images:
        image.load()
    return images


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


def encoded(image: Image.Image, kind: str, **options: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, kind, **options)
    return buffer.getvalue()


def picture(kind: str) -> bytes:
    return encoded(Image.effect_noise((64, 48), 50), kind)


@pytest.mark.parametrize(
    ("content", "count"),
    [
        (pdf(), 1),
        (pdf(10), 10),
        (picture("PNG"), 1),
        (picture("JPEG"), 1),
    ],
    ids=["pdf-1", "pdf-10", "png", "jpeg"],
)
def test_page_count(content: bytes, count: int) -> None:
    assert len(pages(content)) == count


def test_pdf_pages_are_rendered_in_order() -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(200, 400))
    for color in ("red", "blue"):
        canvas.setFillColor(color)
        canvas.rect(0, 200, 200, 200, stroke=0, fill=1)  # üst yarı
        canvas.showPage()
    canvas.setPageRotation(90)
    canvas.showPage()
    canvas.save()
    first, second, turned = pages(buffer.getvalue())
    # Dosyada 400x200 ve 90° dönük duran sayfa dik görünür.
    assert (first.size, turned.size) == ((800, 1600), (800, 1600))
    assert [first.convert("RGB").getpixel((400, y)) for y in (100, 1500)] == [
        (255, 0, 0),
        (255, 255, 255),
    ]
    assert second.convert("RGB").getpixel((400, 100)) == (0, 0, 255)


def test_form_values_are_visible() -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(200, 200))
    canvas.acroForm.textfield(
        name="tutar", value="XXXXXXXX", x=20, y=80, width=160, height=30, borderWidth=0
    )
    canvas.showPage()
    canvas.save()
    (page,) = pages(buffer.getvalue())
    assert min(page.convert("L").tobytes()) < 100


def quadrants() -> Image.Image:
    """Sol üstü kırmızı, geri kalanı beyaz."""
    image = Image.new("RGB", (3000, 1500), "white")
    image.paste("red", (0, 0, 1500, 750))
    return image


def red_corner(image: Image.Image) -> tuple[bool, bool]:
    """Kırmızı bölge (sağda mı, altta mı)."""
    width, height = image.size
    image = image.convert("RGB")
    for right in (False, True):
        for low in (False, True):
            x, y = width // 4 + right * width // 2, height // 4 + low * height // 2
            red, green, _ = image.getpixel((x, y))  # type: ignore[misc]
            if red > 200 and green < 60:
                return right, low
    raise AssertionError("kırmızı bölge yok")


@pytest.mark.parametrize(
    ("orientation", "size", "corner"),
    [
        (1, (1600, 800), (False, False)),
        (3, (1600, 800), (True, True)),
        (6, (800, 1600), (True, False)),
        (8, (800, 1600), (False, True)),
    ],
)
def test_photo_is_upright_and_scaled(
    orientation: int, size: tuple[int, int], corner: tuple[bool, bool]
) -> None:
    exif = Image.Exif()
    exif[0x0112] = orientation
    (page,) = pages(encoded(quadrants(), "JPEG", exif=exif))
    assert (page.size, red_corner(page)) == (size, corner)


@pytest.mark.parametrize("mode", ["L", "CMYK"])
def test_other_jpeg_colors(mode: str) -> None:
    (page,) = pages(encoded(Image.new("RGB", (40, 20), "white").convert(mode), "JPEG"))
    assert page.size == (40, 20)
    assert min(page.convert("L").tobytes()) > 240


@pytest.mark.parametrize("mode", ["1", "L", "P", "LA", "RGB", "RGBA", "I;16"])
def test_png_keeps_pixels_and_loses_metadata(mode: str) -> None:
    from PIL.PngImagePlugin import PngInfo

    info = PngInfo()
    info.add_text("Yazar", "gizli")
    source = Image.effect_noise((64, 48), 50).convert(mode)
    content = encoded(source, "PNG", pnginfo=info)
    assert b"gizli" in content
    (page,) = pages(content)
    assert (page.mode, page.tobytes()) == (source.mode, source.tobytes())
    assert "Yazar" not in page.info


def test_output_is_limited() -> None:
    source = (
        "import sys\n"
        "from docflow_worker.inspect_file import OUTPUT_BYTES, limit_resources\n"
        "limit_resources()\n"
        "sys.stdout.buffer.write(b'{}\\n' + bytes(OUTPUT_BYTES))\n"
    )
    with pytest.raises(DocumentError, match="DOCUMENT_REJECTED"):
        isolated(b"x", script(source))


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
    users = {p.name for p in package.rglob("*.py") if "import pypdfium2" in p.read_text("utf-8")}
    assert users == {"inspect_file.py", "read_codes.py", "read_file.py"}


SEALED = """
import ctypes, errno, json, os, socket, subprocess, sys, threading
from docflow_worker.sandbox import seal
ready, done = threading.Event(), threading.Event()
def attempt(action):
    try:
        action()
    except OSError as error:
        return errno.errorcode[error.errno]
    return "izin verildi"
def connect():
    with socket.socket() as sock:
        sock.connect(("127.0.0.1", 9))
def trace():
    if ctypes.CDLL(None, use_errno=True).ptrace(16, os.getppid(), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "")
actions = {
    "dosya": lambda: open("/etc/hostname"),
    "sir": lambda: open(f"/proc/{os.getppid()}/environ"),
    "yazma": lambda: open("/tmp/yalitim", "w"),
    "klasor": lambda: os.listdir("/"),
    "ag": connect,
    "program": lambda: os.execv(sys.executable, [sys.executable]),
    "surec": os.fork,
    "sinyal": lambda: os.kill(os.getppid(), 0),
    "izleme": trace,
}
result = {}
def other():
    ready.wait()
    result["is parcacigi"] = attempt(lambda: open("/etc/hostname"))
thread = threading.Thread(target=other)
thread.start()
before = {name: attempt(actions[name]) for name in ("dosya", "sir", "sinyal")}
seal()
ready.set(); thread.join()
result |= {name: attempt(action) for name, action in actions.items()}
print(json.dumps({"before": before, "after": result}))
"""


def test_sealed_process_reaches_nothing() -> None:
    result = isolated(b"x", script(SEALED))
    # Karşılaştırma: kapanmadan önce üst sürecin ortam değişkenleri bile okunabiliyor.
    assert set(result["before"].values()) == {"izin verildi"}
    assert len(result["after"]) == 10
    assert set(result["after"].values()) == {"EPERM"}


@pytest.mark.parametrize(
    "module",
    [
        "inspect_file",
        "layers.ocr.read_file",
        "layers.ocr.read_codes",
        "layers.structured.read_ubl",
    ],
)
def test_every_reader_is_sealed_before_the_document(module: str) -> None:
    """Belge okunurken filtre açık olmalı: 2 = SECCOMP_MODE_FILTER."""
    source = (
        "import json, runpy, sys\n"
        "status = open('/proc/self/status')\n"
        "class Input:\n"
        "    @property\n"
        "    def buffer(self): return self\n"
        "    def read(self):\n"
        "        mode = next(x for x in status if x.startswith('Seccomp:')).split()[1]\n"
        "        print(json.dumps({'mode': mode})); sys.stdout.flush(); sys.exit()\n"
        "sys.stdin = Input()\n"
        "sys.argv = ['x']\n"
        f"runpy.run_module('docflow_worker.{module}', run_name='__main__')\n"
    )
    assert isolated(b"x", script(source)) == {"mode": "2"}


def test_unknown_machine_does_not_open_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("platform.machine", lambda: "riscv64")
    with pytest.raises(RuntimeError, match="riscv64"):
        sandbox.seal()


def test_payload_hidden_in_the_file_does_not_reach_the_preview() -> None:
    """Tarayıcıya giden tek görüntü budur; yüklenen dosyanın kendisi verilmez."""
    payload = b"<script>zararli</script>"
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(200, 200))
    canvas.setTitle(payload.decode())
    canvas.showPage()
    canvas.save()
    for content in (
        picture("PNG") + payload,
        picture("JPEG") + payload,
        encoded(Image.new("RGB", (40, 20)), "JPEG", comment=payload),
        buffer.getvalue() + payload,
    ):
        assert payload in content
        with TemporaryFile() as file, TemporaryFile() as output:
            file.write(content)
            assert len(run_isolated(INSPECT, file, output, 20)["pages"]) == 1
            output.seek(0)
            assert payload not in output.read()
