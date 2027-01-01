"""Vergi numarasının ortak biçimi ve denetim haneleri (VKN, TCKN)."""

from __future__ import annotations


def normal(number: str) -> str:
    """Boşluk, nokta ve çizgi atılır: `000 071 2688` ile `0000712688` aynı numaradır."""
    return "".join(c for c in number if c.isalnum()).upper()


def is_valid(number: str) -> bool | None:
    """10 hane VKN, 11 hane TCKN sayılır. Yabancı numaranın kuralı bilinmez: None."""
    if not (number.isascii() and number.isdigit() and len(number) in (10, 11)):
        return None
    return is_vkn(number) if len(number) == 10 else is_tckn(number)


def is_vkn(number: str) -> bool:
    total = 0
    for index, digit in enumerate(map(int, number[:9])):
        shifted = (digit + 9 - index) % 10
        if shifted:
            total += (shifted * 2 ** (9 - index)) % 9 or 9
    return -total % 10 == int(number[9])


def is_tckn(number: str) -> bool:
    digits = list(map(int, number))
    tenth = (sum(digits[0:9:2]) * 7 - sum(digits[1:8:2])) % 10
    return digits[0] != 0 and digits[9] == tenth and digits[10] == sum(digits[:10]) % 10
