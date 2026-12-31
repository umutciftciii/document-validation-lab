"""Dijital PDF'ten taranmış belge veya telefon fotoğrafı benzeri kopya üretir."""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from random import Random

import pypdfium2
from PIL import Image, ImageFilter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from .layouts import HEIGHT, WIDTH, Box


@dataclass(frozen=True)
class Quality:
    dpi: int
    max_angle: float
    noise: float
    blur: float
    shade: int
    jpeg: int


QUALITIES = {
    "temiz": Quality(dpi=200, max_angle=0, noise=0, blur=0, shade=0, jpeg=95),
    "tarama": Quality(dpi=200, max_angle=0.8, noise=0.06, blur=0.4, shade=0, jpeg=80),
    "foto": Quality(dpi=150, max_angle=2.5, noise=0.1, blur=0.7, shade=70, jpeg=65),
}


def rotate_box(box: Box, angle: float, width: int, height: int) -> Box:
    """Sayfa merkezinde `angle` derece döndürülen kutuyu saran yeni kutu."""
    sine, cosine = math.sin(math.radians(angle)), math.cos(math.radians(angle))
    points = []
    for x in (box[0], box[2]):
        for y in (box[1], box[3]):
            dx, dy = (x - 0.5) * width, (y - 0.5) * height
            points.append(
                (
                    (dx * cosine + dy * sine) / width + 0.5,
                    (-dx * sine + dy * cosine) / height + 0.5,
                )
            )
    xs, ys = zip(*points, strict=True)
    return (max(0.0, min(xs)), max(0.0, min(ys)), min(1.0, max(xs)), min(1.0, max(ys)))


@dataclass(frozen=True)
class ScannedPage:
    image: Image.Image
    angle: float

    def move(self, box: Box) -> Box:
        return rotate_box(box, self.angle, *self.image.size)


def scan(pdf: bytes, quality: Quality, rng: Random) -> list[ScannedPage]:
    pages = []
    document = pypdfium2.PdfDocument(pdf)
    try:
        for page in document:
            image = page.render(scale=quality.dpi / 72, grayscale=True).to_pil()
            page.close()
            angle = rng.uniform(-quality.max_angle, quality.max_angle)
            image = image.rotate(angle, Image.Resampling.BICUBIC, fillcolor=255)
            if quality.blur:
                image = image.filter(ImageFilter.GaussianBlur(quality.blur))
            if quality.shade:
                # Bir kenardan diğerine koyulaşan ışık.
                shadow = Image.linear_gradient("L").rotate(90).resize(image.size)
                dark = image.point(lambda value: max(0, value - quality.shade))
                image = Image.composite(dark, image, shadow)
            if quality.noise:
                # PIL'in gürültüsü tohum almaz; aynı set için kendi baytlarımız.
                noise = Image.frombytes("L", image.size, rng.randbytes(image.width * image.height))
                image = Image.blend(image, noise, quality.noise)
            pages.append(ScannedPage(image, angle))
    finally:
        document.close()
    return pages


def to_jpeg(image: Image.Image, quality: Quality) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality.jpeg, dpi=(quality.dpi, quality.dpi))
    return buffer.getvalue()


def to_png(image: Image.Image, quality: Quality) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", dpi=(quality.dpi, quality.dpi))
    return buffer.getvalue()


def to_pdf(pages: list[ScannedPage], quality: Quality) -> bytes:
    """Yalnızca görüntü içeren PDF; metin katmanı yoktur."""
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(WIDTH, HEIGHT), invariant=1)
    for page in pages:
        image = ImageReader(io.BytesIO(to_jpeg(page.image, quality)))
        canvas.drawImage(image, 0, 0, WIDTH, HEIGHT)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()
