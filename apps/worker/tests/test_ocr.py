"""Belge okuma: metin katmanı ve OCR'ın modelsiz sınanabilen kısmı. Modelle okuma: tests/stack."""

from __future__ import annotations

import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

import numpy
import pytest
from docflow_contracts.layers import SourceFile
from docflow_contracts.types import DocumentText
from docflow_worker.errors import DocumentError
from docflow_worker.isolation import run_isolated
from docflow_worker.layers.ocr import local
from docflow_worker.layers.ocr.local import READ, LocalOcr
from docflow_worker.layers.ocr.read_file import (
    DETECTOR,
    RECOGNIZER,
    decode,
    is_dotless,
    lira,
    ordered,
    photo,
    read_text_layer,
    shrink,
    split_letters,
)
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from tests.samples.generate import generate

from .test_isolation import encoded, pages, pdf

SIZE = (300, 400)


def drawn(draw: Callable[[Canvas], None], rotation: int = 0) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=SIZE)
    canvas.setPageRotation(rotation)
    draw(canvas)
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def text_layer(content: bytes) -> list[Any]:
    with TemporaryFile() as file, TemporaryFile() as output:
        file.write(content)
        run_isolated(READ, file, output, 20)
        found: list[Any] = json.load(output)
    return found


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_words_lie_where_the_preview_shows_them(rotation: int) -> None:
    """Kutu, kullanıcının gördüğü sayfa görüntüsünde yazının üstüne düşer."""
    content = drawn(lambda canvas: canvas.drawString(40, 250, "Tutar: 1.234,56"), rotation)
    ((first, second),) = text_layer(content)
    assert [first["text"], second["text"]] == ["Tutar:", "1.234,56"]
    (page,) = pages(content)
    ink = page.convert("L").point(lambda value: 255 * (value < 128))
    x0, y0, x1, y1 = ink.getbbox() or pytest.fail("yazı görünmüyor")
    across = (0, 2, x0 / page.width, x1 / page.width)
    for low, high, start, end in (across, (1, 3, y0 / page.height, y1 / page.height)):
        edges = [word["bbox"][edge] for word in (first, second) for edge in (low, high)]
        assert min(edges) - 0.005 <= start
        assert end <= max(edges) + 0.005
        assert max(edges) - min(edges) < end - start + 0.04
    assert first["bbox"] != second["bbox"]


def test_cropped_page_uses_the_visible_area() -> None:
    def draw(canvas: Canvas) -> None:
        canvas.setCropBox((100, 200, 300, 400))
        canvas.drawString(110, 210, "alt")

    ((word,),) = text_layer(drawn(draw))
    x0, _, _, y1 = word["bbox"]
    assert (x0, y1) == pytest.approx((0.05, 0.96), abs=0.03)


def test_scanned_page_with_a_stamp_is_not_a_text_layer() -> None:
    scan = ImageReader(Image.new("RGB", (30, 40), "white"))

    def draw(canvas: Canvas, share: float) -> None:
        canvas.drawImage(scan, 0, 0, SIZE[0], SIZE[1] * share)
        canvas.drawString(20, 380, "Evrak 12")

    assert text_layer(drawn(lambda canvas: draw(canvas, 1))) == [None]
    assert text_layer(drawn(lambda canvas: draw(canvas, 0.3))) != [None]


def test_page_without_text_is_not_a_text_layer() -> None:
    assert text_layer(drawn(lambda canvas: canvas.rect(10, 10, 50, 50))) == [None]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (pdf(11), "PAGE_LIMIT_EXCEEDED"),
        (pdf(encrypt="parola"), "DOCUMENT_ENCRYPTED"),
        (b"%PDF-1.7\n%%EOF\n", "DOCUMENT_REJECTED"),
    ],
)
def test_bad_documents(content: bytes, expected: str) -> None:
    with pytest.raises(DocumentError, match=expected):
        text_layer(content)


# --- Adaptör ---


@pytest.fixture
def ocr(tmp_path: Path) -> LocalOcr:
    for name in (DETECTOR, RECOGNIZER):
        (tmp_path / f"{name}.onnx").touch()
    return LocalOcr(tmp_path, 200)


def test_missing_model_stops_the_worker(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        LocalOcr(tmp_path, 200)


def test_only_pages_without_text_go_to_ocr(ocr: LocalOcr, monkeypatch: pytest.MonkeyPatch) -> None:
    word = {"text": "a", "bbox": [0, 0, 1, 1]}
    code = {"text": "k", "bbox": [0, 0, 1, 1]}
    calls = []

    def fake(command: tuple[str, ...], _: Any, output: Any, seconds: float) -> dict[str, Any]:
        if command == local.READ_CODES:
            output.write(b'[[], [{"text":"k","bbox":[0,0,1,1]}], []]')
            output.seek(0)
            return {}
        arguments = command[len(READ) :]
        calls.append((arguments, seconds))
        output.write(b"[[], []]" if arguments else b'[null, [{"text":"a","bbox":[0,0,1,1]}], null]')
        output.seek(0)
        return {}

    monkeypatch.setattr(local, "run_isolated", fake)
    text = ocr.read(SourceFile(io.BytesIO(), "application/pdf", b"", 3))
    assert text == DocumentText.model_validate(
        {
            "pages": [
                {"number": 1, "source": "ocr", "words": []},
                {"number": 2, "source": "text_layer", "words": [word], "codes": [code]},
                {"number": 3, "source": "ocr", "words": []},
            ]
        }
    )
    assert [arguments[1:] for arguments, _ in calls] == [(), ("200", "1,3")]


@pytest.mark.parametrize("answer", [b"{}", b"[[], []]", b"[[1]]", b"x"])
def test_nonsense_from_the_child_is_rejected(
    ocr: LocalOcr, monkeypatch: pytest.MonkeyPatch, answer: bytes
) -> None:
    def fake(_: Any, __: Any, output: Any, ___: float) -> dict[str, Any]:
        output.write(answer)
        output.seek(0)
        return {}

    monkeypatch.setattr(local, "run_isolated", fake)
    with pytest.raises(DocumentError, match="DOCUMENT_REJECTED"):
        ocr.read(SourceFile(io.BytesIO(), "image/png", b"", 1))


# --- Karekod ---


def qr_png(text: str, turns: int = 0) -> bytes:
    import zxingcpp

    code = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    drawn = Image.fromarray(numpy.array(code.to_image(scale=4)))
    page = Image.new("L", (600, 800), "white")
    page.paste(drawn, (60, 40))
    return encoded(page.rotate(90 * turns, expand=True), "PNG")


def read_codes(content: bytes) -> Any:
    with TemporaryFile() as file, TemporaryFile() as output:
        file.write(content)
        run_isolated(local.READ_CODES, file, output, 20)
        return json.load(output)


@pytest.mark.parametrize("turns", [0, 1, 2])
def test_code_is_read_where_it_is_printed(turns: int) -> None:
    ((code,),) = read_codes(qr_png("şifre: 1", turns))
    assert code["text"] == "şifre: 1"
    x0, y0, x1, y1 = code["bbox"]
    assert 0 <= x0 < x1 <= 1
    assert 0 <= y0 < y1 <= 1
    assert (x0 < 0.5, y0 < 0.5) == [(True, True), (True, False), (False, False)][turns]


@pytest.mark.parametrize(
    "name", ["01-klasik-sade", "04-klasik-karekod-farkli", "08-bantli-sade", "05-klasik"]
)
def test_codes_of_samples(name: str) -> None:
    sample = next(sample for sample in generate() if sample.name.startswith(name))
    found = [json.loads(code["text"]) for page in read_codes(sample.content) for code in page]
    assert found == ([] if sample.invoice.qr is None else [sample.invoice.qr])


def test_unreadable_codes_do_not_stop_the_document(
    ocr: LocalOcr, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake(command: tuple[str, ...], _: Any, output: Any, __: float) -> dict[str, Any]:
        if command == local.READ_CODES:
            raise DocumentError("PROCESSING_TIMEOUT")
        output.write(b"[[]]")
        output.seek(0)
        return {}

    monkeypatch.setattr(local, "run_isolated", fake)
    (page,) = ocr.read(SourceFile(io.BytesIO(), "image/png", b"", 1)).pages
    assert page.codes == []


# --- Görüntü ve harfler ---


def test_ctc_drops_repeats_and_blanks() -> None:
    letters = ["", "a", "b", " "]
    path = [1, 1, 0, 1, 3, 2, 0]
    scores = numpy.full((len(path), len(letters)), 0.01)
    scores[range(len(path)), path] = [0.9, 0.8, 0.9, 0.7, 0.9, 0.6, 0.9]
    found = decode(scores, letters)
    assert found == [("a", 0, 0.9), ("a", 3, 0.7), (" ", 4, 0.9), ("b", 5, 0.6)]
    assert [[letter for letter, _, _ in part] for part in split_letters(found)] == [
        ["a", "a"],
        ["b"],
    ]


@pytest.mark.parametrize(
    ("dotted", "share", "dotless"), [(False, 0.3, True), (True, 0.3, False), (False, 0.01, False)]
)
def test_unsure_i_is_decided_by_its_dot(dotted: bool, share: float, dotless: bool) -> None:
    line = numpy.full((48, 60), 255.0)
    line[16:38, 29:32] = 0
    if dotted:
        line[8:12, 29:32] = 0
    assert is_dotless(line, 30.0, share) is dotless


def test_romanian_s_is_the_turkish_letter() -> None:
    assert decode(numpy.array([[0.1, 0.9]]), ["", "ș"])[0][0] == "ş"


@pytest.mark.parametrize(
    ("text", "before", "expected"),
    [
        ("t", "1.250,00", "₺"),
        ("ξ", "20,272.01", "₺"),
        ("t1161,92", "", "₺1161,92"),
        ("t", "5", "t"),  # beş ton
        ("€", "1.250,00", "€"),
        ("tane", "1.250,00", "tane"),
    ],
)
def test_lira_sign_missing_from_the_letters(text: str, before: str, expected: str) -> None:
    assert lira(text, before) == expected


def test_corners_start_at_top_left() -> None:
    corners = numpy.array([[90, 42], [10, 12], [92, 10], [8, 40]])
    assert ordered(corners).tolist() == [[10, 12], [92, 10], [90, 42], [8, 40]]


@pytest.mark.parametrize("orientation", [1, 3, 6, 8])
def test_photo_is_turned_like_the_preview(orientation: int) -> None:
    image = Image.new("RGB", (120, 60), "white")
    image.paste("red", (0, 0, 60, 30))
    exif = Image.Exif()
    exif[0x0112] = orientation
    content = encoded(image, "JPEG", exif=exif)
    (preview,) = pages(content)
    expected = numpy.asarray(preview.convert("RGB")).astype(int)
    found = photo(content)[:, :, ::-1].astype(int)
    assert found.shape == expected.shape
    assert abs(found - expected).mean() < 5


def test_large_images_are_reduced_to_the_page_resolution() -> None:
    assert shrink(numpy.zeros((4680, 2340, 3), numpy.uint8), 200).shape == (2340, 1170, 3)
    assert shrink(numpy.zeros((100, 50, 3), numpy.uint8), 200).shape == (100, 50, 3)


def test_onnx_runtime_reports_nothing() -> None:
    """Kullanım bilgisi toplama kapalıyken kitaplık gönderici iş parçacığını hiç açmaz."""
    source = (
        "import json, os, sys\n"
        "from docflow_worker.layers.ocr import read_file\n"
        "class Ready(Exception): pass\n"
        "def model(path):\n"
        "    import onnxruntime\n"
        "    raise Ready\n"
        "read_file.Ocr = model\n"
        "sys.argv = ['x', 'models', '200', '1']\n"
        "try:\n"
        "    read_file.main()\n"
        "except Ready:\n"
        "    threads = len(os.listdir('/proc/self/task'))\n"
        "    print(json.dumps({'threads': threads}))\n"
    )
    with TemporaryFile() as file, TemporaryFile() as output:
        result = run_isolated((sys.executable, "-I", "-c", source), file, output, 20)
    assert result == {"threads": 1}


def test_hyphen_at_the_line_end_survives() -> None:
    """PDFium bölünen kelimenin tiresini denetim karakteri olarak verir."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer)
    canvas.drawString(72, 700, "Talep SA-")
    canvas.drawString(72, 686, "kodu belgede")
    canvas.save()
    (words,) = read_text_layer(buffer.getvalue())
    assert words is not None
    assert "\x02" not in json.dumps(words, ensure_ascii=False)
    assert "-" in "".join(str(word["text"]) for word in words)
