"""Yalıtılmış süreçte çalışır: dosyanın sayfalarındaki kelimeleri ve yerlerini okur.

Bağımsız değişken yoksa yalnızca PDF'in metin katmanını okur. `<model klasörü> <dpi> <sayfa,...>`
verilirse o sayfaları PP-OCRv5 mobil algılama ve Latin tanıma modelleriyle okur. Girdi stdin'den
gelir; stdout'a önce tek satır JSON, sonra sayfaların JSON'u yazılır. Çağıran `local.py`.
"""

from __future__ import annotations

import ctypes
import io
import json
import math
import os
import re
import resource
import sys
from importlib.resources import files
from pathlib import Path
from typing import Any, cast

from docflow_worker.errors import DocumentError
from docflow_worker.inspect_file import (
    EXIF_ROTATIONS,
    MAX_PAGES,
    PNG_SIGNATURE,
    exif_orientation,
    limit_resources,
    pdf_errors,
)
from docflow_worker.layers.ocr.boxes import CHECKED, EMPTY, Square, erase, squares
from docflow_worker.sandbox import seal

DETECTOR = "PP-OCRv5_mobile_det"
RECOGNIZER = "latin_PP-OCRv5_mobile_rec"

# Modeller ve çalışma belleği; ölçüm docs/09'da.
OCR_MEMORY_BYTES = 5 * 1024**3 // 2
OCR_CPU_SECONDS = 240
THREADS = 2
# A4 uzun kenarı. Daha büyük görüntü ve sayfa bu boya küçültülür.
LONG_SIDE_INCHES = 11.7

# Algılama: ham olasılık haritasından kutuya (modelin inference.yml değerleri).
PIXEL_THRESHOLD = 0.3
BOX_THRESHOLD = 0.6
UNCLIP_RATIO = 1.5
MAX_BOXES = 1000
MIN_BOX = 3
# Tanıma
LINE_HEIGHT = 48
MIN_LINE_WIDTH = 320
MAX_LINE_WIDTH = 3200

# Bir sayfanın metin katmanına güvenilmeyen haller
MAX_IMAGE_SHARE = 0.5
MAX_BROKEN_SHARE = 0.1

# İşaret kutusu aranan görüntü
MARK_DPI = 200
# PDFium satır sonunda bölünen kelimenin tiresini bu denetim karakteriyle verir.
LINE_END_HYPHEN = 2
# Kutunun içinde bunlardan biri varsa işaret değil, harf veya rakam hanesidir.
LETTERS = frozenset("0123456789ABCÇDEFGĞHIİJKLMNOÖPQRSŞTUÜVWYZabcçdefgğhıijklmnoöpqrsştuüvwyz")

type Box = tuple[float, float, float, float]
type Word = dict[str, object]


def make_word(text: str, box: Box, confidence: float | None = None) -> Word:
    edges = [round(min(max(float(edge), 0.0), 1.0), 5) for edge in box]
    word: Word = {"text": text, "bbox": edges}
    if confidence is not None:
        word["confidence"] = round(min(max(confidence, 0.0), 1.0), 4)
    return word


def mark(square: Square, image: Any) -> Word:
    height, width = image.shape[:2]
    box = (square.left / width, square.top / height, square.right / width, square.bottom / height)
    return make_word(CHECKED if square.checked else EMPTY, box)


# --- Metin katmanı ---


def text_words(page: Any) -> list[Word]:
    """Harf kutularından kelimeler. Koordinatlar sayfanın döndürülmüş, kırpılmış haline göredir."""
    from pypdfium2 import raw

    text = page.get_textpage()
    scale = 100_000
    x, y = ctypes.c_int(), ctypes.c_int()

    def place(left: float, top: float) -> tuple[float, float]:
        raw.FPDF_PageToDevice(page, 0, 0, scale, scale, 0, left, top, x, y)
        return x.value / scale, y.value / scale

    words: list[Word] = []
    letters: list[str] = []
    edges: list[Box] = []

    def flush() -> None:
        if letters:
            lefts, tops, rights, bottoms = zip(*edges, strict=True)
            box = (min(lefts), min(tops), max(rights), max(bottoms))
            words.append(make_word("".join(letters), box))
        letters.clear()
        edges.clear()

    for index in range(text.count_chars()):
        code = raw.FPDFText_GetUnicode(text, index)
        letter = chr(code) if 0 < code < 0x110000 and not 0xD800 <= code < 0xE000 else "\ufffd"
        if code == LINE_END_HYPHEN:
            letter = "-"
        if letter.isspace() or code == 0:
            flush()
            continue
        left, bottom, right, top = text.get_charbox(index, loose=True)
        first, second = place(left, top), place(right, bottom)
        box = (
            min(first[0], second[0]),
            min(first[1], second[1]),
            max(first[0], second[0]),
            max(first[1], second[1]),
        )
        letters.append(letter)
        edges.append(box)
    flush()
    return words


def layer_is_usable(page: Any, words: list[Word]) -> bool:
    """Taranmış sayfanın üstündeki damga veya bozuk kodlanmış yazı metin katmanı sayılmaz."""
    from pypdfium2 import raw

    text = "".join(str(word["text"]) for word in words)
    if not text:
        return False
    broken = sum(1 for c in text if c == "\ufffd" or c < " " or "\ue000" <= c <= "\uf8ff")
    if broken > MAX_BROKEN_SHARE * len(text):
        return False
    width, height = page.get_size()
    largest = 0.0
    for image in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, bottom, right, top = image.get_bounds()
        largest = max(largest, (right - left) * (top - bottom))
    return bool(largest <= MAX_IMAGE_SHARE * width * height)


def with_marks(words: list[Word], image: Any) -> list[Word]:
    """Kutunun içine basılmış çarpının yerine kutu geçer; yazıya denk gelen kare kutu değildir."""
    marks: list[Word] = []
    for square in squares(image):
        found = mark(square, image)
        under = [word for word in words if centre_in(word, found) or centre_in(found, word)]
        if all(len(text := str(word["text"])) == 1 and text not in LETTERS for word in under):
            marks.append(found)
            words = [word for word in words if word not in under]
    return words + marks


def centre_in(one: Word, other: Word) -> bool:
    left, top, right, bottom = cast("list[float]", one["bbox"])
    x0, y0, x1, y1 = cast("list[float]", other["bbox"])
    return x0 <= (left + right) / 2 <= x1 and y0 <= (top + bottom) / 2 <= y1


def read_text_layer(content: bytes) -> list[list[Word] | None]:
    import pypdfium2

    with pdf_errors():
        document = pypdfium2.PdfDocument(content)
        if len(document) > MAX_PAGES:
            raise DocumentError("PAGE_LIMIT_EXCEEDED")
        document.init_forms()
        pages: list[list[Word] | None] = []
        for page in document:
            words = text_words(page)
            usable = layer_is_usable(page, words)
            pages.append(with_marks(words, pdf_image(page, MARK_DPI)) if usable else None)
        return pages


# --- OCR ---


class Ocr:
    """Resmî ONNX modelleri; ön ve son işleme PaddleOCR 3.8 ile aynı sonucu verir."""

    def __init__(self, models: Path) -> None:
        import cv2
        import onnxruntime

        cv2.setNumThreads(1)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.inter_op_num_threads = 1
        options.log_severity_level = 3
        # Havuz, her yeni görüntü boyunda büyür ve geri verilmez.
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False

        def session(name: str) -> Any:
            return onnxruntime.InferenceSession(
                str(models / f"{name}.onnx"), options, providers=["CPUExecutionProvider"]
            )

        self.detector = session(DETECTOR)
        self.recognizer = session(RECOGNIZER)
        letters = files(__package__).joinpath("latin_letters.txt").read_text(encoding="utf-8")
        self.letters = ["", *letters.split("\n"), " "]  # ilki CTC boşluğu

    def dotless(self, scores: Any) -> float:
        """Modelin i dediği adımda ı harfinin payı."""
        dotted, dotless = (float(scores[self.letters.index(letter)]) for letter in "iı")
        return dotless / (dotted + dotless)

    def lines(self, image: Any) -> list[Any]:
        """Yazı satırlarının dört köşesi (sol üstten saat yönünde), yukarıdan aşağıya."""
        import cv2
        import numpy

        height, width = image.shape[:2]
        size = [max(round(side / 32) * 32, 32) for side in (width, height)]
        pixels = cv2.resize(image, size).astype(numpy.float32) / 255
        pixels -= numpy.array([0.485, 0.456, 0.406], numpy.float32)
        pixels /= numpy.array([0.229, 0.224, 0.225], numpy.float32)
        [scores] = self.detector.run(None, {"x": pixels.transpose(2, 0, 1)[None]})
        scores = scores[0, 0]
        mask = (scores > PIXEL_THRESHOLD).astype(numpy.uint8) * 255
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        stretch = numpy.array([width / scores.shape[1], height / scores.shape[0]])
        found = []
        for contour in contours[:MAX_BOXES]:
            center, sides, angle = cv2.minAreaRect(contour)
            if min(sides) < MIN_BOX:
                continue
            corners = cv2.boxPoints((center, sides, angle))
            if mean_score(scores, corners) < BOX_THRESHOLD:
                continue
            # Model yazının çekirdeğini bulur; kutu her yönde aynı pay kadar genişler.
            margin = sides[0] * sides[1] * UNCLIP_RATIO / (2 * (sides[0] + sides[1]))
            grown = (sides[0] + 2 * margin, sides[1] + 2 * margin)
            corners = cv2.boxPoints((center, grown, angle)) * stretch
            found.append(ordered(corners).clip([0, 0], [width, height]))
        return sorted(found, key=lambda box: (box[0][1], box[0][0]))

    def words(self, image: Any, corners: Any) -> list[Word]:
        import cv2
        import numpy

        corners = corners.astype(numpy.float32)
        width = int(max(distance(corners, 0, 1), distance(corners, 2, 3)))
        height = int(max(distance(corners, 0, 3), distance(corners, 1, 2)))
        if min(width, height) < 1:
            return []
        if height >= 1.5 * width:  # dikey yazı
            corners = numpy.roll(corners, -1, axis=0)
            width, height = height, width
        target = numpy.array(
            [[0, 0], [width, 0], [width, height], [0, height]], dtype=numpy.float32
        )
        matrix = cv2.getPerspectiveTransform(corners, target)
        line = cv2.warpPerspective(
            image, matrix, (width, height), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        used = min(math.ceil(LINE_HEIGHT * width / height), MAX_LINE_WIDTH)
        full = max(used, MIN_LINE_WIDTH)
        pixels = numpy.zeros((1, 3, LINE_HEIGHT, full), numpy.float32)
        small = cv2.resize(line, (used, LINE_HEIGHT)).astype(numpy.float32)
        pixels[0, :, :, :used] = small.transpose(2, 0, 1) / 127.5 - 1
        [scores] = self.recognizer.run(None, {"x": pixels})
        letters = decode(scores[0], self.letters)
        for index, (letter, at, confidence) in enumerate(letters):
            if letter == "i" and is_dotless(
                small.min(axis=2), (at + 0.5) * full / scores.shape[1], self.dotless(scores[0, at])
            ):
                letters[index] = "ı", at, confidence

        size = numpy.array([image.shape[1], image.shape[0]])
        across, down = corners[1] - corners[0], corners[3] - corners[0]
        step = full / used / scores.shape[1]

        def place(start: int, end: int) -> Box:
            points = numpy.array(
                [
                    corners[0] + across * min(edge * step, 1) + down * side
                    for edge in (start, end)
                    for side in (0, 1)
                ]
            )
            low, high = points.min(axis=0) / size, points.max(axis=0) / size
            return float(low[0]), float(low[1]), float(high[0]), float(high[1])

        words: list[Word] = []
        for part in split_letters(letters):
            text = "".join(letter for letter, _, _ in part)
            confidence = min(score for _, _, score in part)
            text = lira(text, str(words[-1]["text"]) if words else "")
            words.append(make_word(text, place(part[0][1], part[-1][1] + 1), confidence))
        return words

    def read(self, image: Any) -> list[Word]:
        found = squares(image)
        clean = erase(image, found) if found else image
        words = [word for corners in self.lines(clean) for word in self.words(clean, corners)]
        return words + [mark(square, image) for square in found]


type Letter = tuple[str, int, float]
LIRA_READINGS = frozenset("tξε±")
AMOUNT = re.compile(r"[\d.,]*\d[.,]\d\d")
DOTLESS_SHARE = 0.05
DOT_INK = 0.1  # boşluğun üstündeki koyuluk; 1 yazının kendi rengidir
SAME_LETTER = {"ș": "ş", "Ș": "Ş"}  # alttan virgüllü Rumence harf, Türkçe cedilla yerine


def decode(scores: Any, letters: list[str]) -> list[Letter]:
    """CTC: art arda yinelenen ve boş adımlar atılır. Harf, adımı ve olasılığıyla döner."""
    best = scores.argmax(axis=1)
    found, previous = [], 0
    for step, index in enumerate(best):
        if index not in (0, previous):
            letter = SAME_LETTER.get(letters[index], letters[index])
            found.append((letter, step, float(scores[step, index])))
        previous = index
    return found


def is_dotless(line: Any, x: float, share: float) -> bool:
    """Model seyrek gördüğü ı harfini i sayabilir; kararsızsa gövdenin üstünde nokta aranır.

    `line` 48 piksel yüksekliğinde gri satır, `x` harfin yeridir. Gerçek i'de `share` sıfırdır.
    """
    import numpy

    if share < DOTLESS_SHARE:
        return False
    dark, light = numpy.percentile(line, (2, 90))
    left = max(int(x) - 10, 0)
    ink = ((light - line[:, left : int(x) + 11]) / max(light - dark, 1)).clip(0, 1)
    stems = ink[22:34].mean(axis=0) - abs(numpy.arange(ink.shape[1]) + left + 0.5 - x) / 60
    stem = int(stems.argmax())
    column = ink[:, max(stem - 1, 0) : stem + 2].max(axis=1)
    top = 26
    while top > 0 and column[top - 1] > 0.5 * ink[22:34, stem].mean():
        top -= 1
    gap = 1.0
    dot = 0.0
    for value in column[max(top - 13, 0) : top][::-1]:
        gap = min(gap, float(value))
        dot = max(dot, float(value) - gap)
    return dot < DOT_INK


def lira(text: str, before: str) -> str:
    """Modelin harf listesinde ₺ yoktur; tutarın yanındaki ₺ bu işaretlerden biri olarak okunur.

    € de olabilir, ama gerçek euro da öyle okunur; o yüzden € değiştirilmez.
    """
    if text in LIRA_READINGS and AMOUNT.fullmatch(before):
        return "₺"
    if text[0] in LIRA_READINGS and AMOUNT.fullmatch(text[1:]):
        return "₺" + text[1:]
    return text


def split_letters(letters: list[Letter]) -> list[list[Letter]]:
    parts: list[list[Letter]] = [[]]
    for letter in letters:
        if letter[0].isspace():
            parts.append([])
        else:
            parts[-1].append(letter)
    return [part for part in parts if part]


def distance(corners: Any, first: int, second: int) -> float:
    return math.dist(corners[first], corners[second])


def ordered(corners: Any) -> Any:
    """Köşeleri sol üstten başlayıp saat yönünde sıralar."""
    import numpy

    by_x = corners[numpy.argsort(corners[:, 0], kind="stable")]
    left = by_x[:2][numpy.argsort(by_x[:2, 1], kind="stable")]
    right = by_x[2:][numpy.argsort(by_x[2:, 1], kind="stable")]
    return numpy.array([left[0], right[0], right[1], left[1]])


def mean_score(scores: Any, corners: Any) -> float:
    import cv2
    import numpy

    height, width = scores.shape
    low = numpy.floor(corners.min(axis=0)).astype(int).clip(0, [width - 1, height - 1])
    high = numpy.ceil(corners.max(axis=0)).astype(int).clip(0, [width - 1, height - 1])
    mask = numpy.zeros((high[1] - low[1] + 1, high[0] - low[0] + 1), numpy.uint8)
    cv2.fillPoly(mask, [(corners - low).astype(numpy.int32)], 1)
    return float(cv2.mean(scores[low[1] : high[1] + 1, low[0] : high[0] + 1], mask)[0])


def shrink(image: Any, dpi: int) -> Any:
    import cv2

    ratio = LONG_SIDE_INCHES * dpi / max(image.shape[:2])
    if ratio >= 1:
        return image
    size = [max(round(side * ratio), 1) for side in (image.shape[1], image.shape[0])]
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def photo(content: bytes) -> Any:
    """Yönü önizlemeyle aynı kurala göre düzeltir; kutular aynı görüntüye denk gelir."""
    import cv2
    import numpy

    flags = cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION
    image = cv2.imdecode(numpy.frombuffer(content, numpy.uint8), flags)
    if image is None:
        raise DocumentError("DOCUMENT_REJECTED")
    turn = 0 if content.startswith(PNG_SIGNATURE) else exif_orientation(content)
    return numpy.rot90(image, -EXIF_ROTATIONS.get(turn, 0) // 90).copy()


def pdf_image(page: Any, dpi: int) -> Any:
    import cv2
    import numpy

    scale = min(dpi / 72, LONG_SIDE_INCHES * dpi / max(page.get_size()))
    bitmap = page.render(scale=scale, force_bitmap_format=4)  # BGRA
    pixels = numpy.frombuffer(bitmap.buffer, numpy.uint8)
    pixels = pixels.reshape(bitmap.height, bitmap.stride // 4, 4)[:, : bitmap.width]
    return cv2.cvtColor(pixels, cv2.COLOR_BGRA2BGR)


def read_images(content: bytes, ocr: Ocr, dpi: int, numbers: list[int]) -> list[list[Word]]:
    if not content.startswith(b"%PDF-"):
        return [ocr.read(shrink(photo(content), dpi))]
    import pypdfium2

    with pdf_errors():
        document = pypdfium2.PdfDocument(content)
        document.init_forms()
        return [ocr.read(pdf_image(document[number - 1], dpi)) for number in numbers]


def one_blas_thread() -> None:
    """numpy yüklenmeden çağrılır.

    Yoksa çekirdek başına bellek ayrılır. Dahası, süreç kapanırken yeni doğan iş parçacığı
    `rseq` çağrısı reddedildiği için süreci arada bir öldürür.
    """
    os.environ["OPENBLAS_NUM_THREADS"] = "1"


def main() -> None:
    import pypdfium2.raw  # noqa: F401  kitaplık kapanmadan yüklenir

    result: dict[str, object]
    pages: object = None
    try:
        one_blas_thread()
        if len(sys.argv) == 1:
            import cv2

            limit_resources(OCR_MEMORY_BYTES)
            cv2.setNumThreads(1)  # yeni iş parçacığı yasak
            seal()
            pages = read_text_layer(sys.stdin.buffer.read())
        else:
            models, dpi, numbers = sys.argv[1:]
            # ONNX Runtime 1.32 kullanım bilgisini varsayılan olarak Microsoft'a yollar.
            os.environ["ORT_DISABLE_TELEMETRY"] = "1"
            limit_resources(OCR_MEMORY_BYTES, OCR_CPU_SECONDS, processes=None)
            import numpy.ma  # noqa: F401  percentile ilk kullanımda yükler; kapandıktan sonra yüklenemez

            # Model iş parçacıkları açılınca yenisi yasaklanır; dosya ancak bundan sonra okunur.
            ocr = Ocr(Path(models))
            resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
            seal()
            wanted = [int(number) for number in numbers.split(",")]
            pages = read_images(sys.stdin.buffer.read(), ocr, int(dpi), wanted)
        result = {}
    except DocumentError as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "DOCUMENT_REJECTED"}
    output = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    output.write(json.dumps(result) + "\n")
    output.write(json.dumps(pages, ensure_ascii=False))
    output.flush()


if __name__ == "__main__":
    main()
