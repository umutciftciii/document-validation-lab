from __future__ import annotations

import pytest
from docflow_api.documents import clean_filename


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
