from __future__ import annotations

import pytest
from docflow_api.documents import clean_filename, signature


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("Şubat faturası.pdf", "Şubat faturası.pdf"),
        ("S\u0327ubat.pdf", "Şubat.pdf"),
        ("../../etc/passwd", "passwd"),
        ("C:\\belgeler\\a.pdf", "a.pdf"),
        ("a\x00b\r\nc.pdf", "abc.pdf"),
        ("fatura\u202efdp.exe", "faturafdp.exe"),
        ("klasör/", "belge"),
        ("", "belge"),
        ("x" * 300, "x" * 255),
    ],
)
def test_clean_filename(given: str, expected: str) -> None:
    assert clean_filename(given) == expected


@pytest.mark.parametrize(
    ("head", "mime_type"),
    [
        (b"<?xml version='1.0'?><a/>", "application/xml"),
        (b"\xef\xbb\xbf<?xml version='1.0'?><a/>", "application/xml"),
        # Gelir İdaresi'nin yeni örneklerinde XML bildirimi yoktur.
        (
            b'<Invoice xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2">',
            "application/xml",
        ),
        (b"<html>%PDF-1.7", None),
        (b"metin urn:oasis:names:specification:ubl:", None),
        (b"%PDF-1.7", "application/pdf"),
    ],
)
def test_content_decides_the_type(head: bytes, mime_type: str | None) -> None:
    assert signature(head) == mime_type
