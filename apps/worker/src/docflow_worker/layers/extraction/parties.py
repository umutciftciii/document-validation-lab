"""Faturada alıcı ile satıcıyı, çalışma alanının kendi vergi numarasından ayırır.

Gelen faturanın alıcısı çalışma alanıdır: kendi numarasının basıldığı sütun alıcıyı, öbür
numaranınki satıcıyı anlatır. Etikete bakılmaz; her değer yine belgede basılı yerinden alınır.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping

from docflow_contracts.tax_ids import is_valid, normal
from docflow_contracts.types import FieldValue

from docflow_worker.layers.extraction.grounding import NOT_FOUND, UNPROVEN, Row
from docflow_worker.layers.extraction.names import LEGAL_END
from docflow_worker.layers.extraction.reading import Line, Reading, Token, fold, join, segments

LINE_GAP = 2.5  # satır yüksekliği cinsinden; bundan uzak metin aynı bölümde değildir
BESIDE = 4.0  # satır yüksekliği cinsinden; etiketle numara arasındaki en geniş boşluk
LABEL_LETTERS = 3
TOLD = ("supplier_tax_id", "buyer_tax_id", "supplier_registry_number")
NUMBER = re.compile(r"\d{10,11}")


def settle_parties(
    answer: Mapping[str, object], fields: Row, reading: Reading, own_ids: Collection[str]
) -> bool:
    """Satıcı yerine alıcı okunduysa düzeltir. Emin olunamıyorsa değerler olduğu gibi kalır.

    True: düzeltildi. Kişiye söylenmelidir, çünkü belge kuruluşun kendi kestiği fatura da olabilir.
    """
    own = {normal(number) for number in own_ids}
    given = normal(str(fields["supplier_tax_id"].value or ""))
    if given not in own and is_valid(given):
        return False
    mine, others = printed_ids(reading, own)
    number = supplier_number(answer, mine, others, reading)
    if not mine or (others and number is None):
        return False
    theirs = [part for place in mine for part in above(place, reading)]
    sellers = above(others[number], reading) if number else []
    name, settled = fields["supplier_name"], given in own
    if not within(name, sellers):
        found = seller_name(answer, sellers, theirs, reading)
        if name.value is None:
            fields["supplier_name"] = found or name
        elif within(name, theirs) and (found or owns_number(name, theirs, answer, reading)):
            fields["supplier_name"] = found or UNPROVEN
            settled = True
    if number:
        token = next(t for t in others[number] if digits_of(t) == number)
        fields["supplier_tax_id"] = reading.value(number, [token])
    else:
        fields["supplier_tax_id"] = NOT_FOUND
    return settled


def digits_of(token: Token) -> str:
    return token.text.strip(".,:;()")


def printed_ids(reading: Reading, own: Collection[str]) -> tuple[list[Line], dict[str, Line]]:
    """Çalışma alanının numarasının geçtiği parçalar ve geçerli öbür numaralar."""
    mine: list[Line] = []
    others: dict[str, Line] = {}
    for line in reading.lines:
        for part in segments(line):
            for token in part:
                text = digits_of(token)
                if text in own:
                    mine.append(part)
                elif NUMBER.fullmatch(text) and is_valid(text):
                    others.setdefault(text, part)
    return mine, others


def supplier_number(
    answer: Mapping[str, object], mine: list[Line], others: Mapping[str, Line], reading: Reading
) -> str | None:
    """Modelin taraflardan birine verdiği tek numara; yoksa bizimkiyle aynı sözle anılan tek numara.

    Denetim haneleri rastlantıyla tutan telefon veya sipariş numarası satıcı numarası sayılmaz.
    """
    told = [n for n in others if any(n in str(answer.get(key)) for key in TOLD)]
    if not told:
        ours = {word for place in mine for word in label(place, reading)}
        told = [n for n, place in others.items() if ours & label(place, reading)]
    return told[0] if len(told) == 1 else None


def label(place: Line, reading: Reading) -> set[str]:
    """Numaranın yanındaki sözcükler; yanı boşsa üstündeki satırınkiler."""
    line = next(line for line in reading.lines if place[0] in line)
    near = place[0].box[0] - BESIDE * max(token.height for token in place)
    beside = [token for token in line if near <= token.box[2] <= place[-1].box[2]]
    words = {fold(token.text) for token in beside if token.text.strip(".,:;()").isalpha()}
    if not words and (over := above(place, reading)):
        words = {fold(token.text) for token in over[0]}
    return {word for word in words if len(word) >= LABEL_LETTERS}


def above(place: Line, reading: Reading) -> list[Line]:
    """Parçayla aynı sütunda, aralıksız yukarı giden parçalar; en yakını başta."""
    found: list[Line] = []
    start = next(i for i, line in enumerate(reading.lines) if place[0] in line)
    current = place
    for line in reversed(reading.lines[:start]):
        if line[0].page != place[0].page:
            break
        x0, y0, x1, _ = join(current)
        for part in segments(line):
            left, _, right, bottom = join(part)
            shared = min(x1, right) - max(x0, left)
            if shared >= 0.5 * min(x1 - x0, right - left):
                if y0 - bottom > LINE_GAP * part[0].height:
                    return found
                found.append(part)
                current = part
                break
    return found


def within(value: FieldValue, parts: Collection[Line]) -> bool:
    """Değer bu parçalardan birinde mi basılı?"""
    evidence = value.evidence
    if not (evidence and evidence.bbox):
        return False
    x0, y0 = evidence.bbox[:2]
    for part in parts:
        left, top, right, bottom = join(part)
        if part[0].page == evidence.page and left - 0.005 <= x0 <= right and top <= y0 <= bottom:
            return True
    return False


def in_address(answer: Mapping[str, object], fields: Row, reading: Reading) -> bool:
    """Fatura numarası, bir tarafın adı ile vergi numarası arasındaki adreste mi basılı?"""
    told = reading.find_text(answer["buyer_name"]) if answer.get("buyer_name") else []
    names = [fields["supplier_name"], *(reading.text_value(tokens) for _, tokens in told)]
    for line in reading.lines:
        for token in line:
            if not NUMBER.fullmatch(digits_of(token)):
                continue
            parts = above([token], reading)
            top = next((i for i, p in enumerate(parts) if any(within(n, [p]) for n in names)), 0)
            if within(fields["invoice_number"], parts[:top]):
                return True
    return False


def owns_number(
    name: FieldValue, parts: list[Line], answer: Mapping[str, object], reading: Reading
) -> bool:
    """Ad, numaranın üstünde mi? İki tarafın adı da oradaysa yakın olan numaranın sahibidir."""
    buyer = reading.find_text(answer["buyer_name"]) if answer.get("buyer_name") else []
    other = reading.text_value(buyer[0][1]) if buyer else NOT_FOUND
    order = [
        who
        for part in parts
        for who, value in (("seller", name), ("buyer", other))
        if within(value, [part])
    ]
    return bool(order) and order[0] == "seller"


def seller_name(
    answer: Mapping[str, object], sellers: list[Line], theirs: list[Line], reading: Reading
) -> FieldValue | None:
    """Satıcının sütunundaki ad: modelin gösterdiği yer, yoksa şirket türüyle biten ilk satırlar."""
    top_down = sellers[::-1]
    told = reading.find_text(answer["buyer_name"]) if answer.get("buyer_name") else []
    for _, tokens in told:
        text = " ".join(token.text for token in tokens)
        value = reading.text_value(tokens)
        if within(value, sellers) and not within(value, theirs) and is_name(text):
            return value
    for start in range(len(top_down)):
        name: Line = []
        for part in top_down[start : start + 3]:
            if not is_name(" ".join(token.text for token in part)) or part in theirs:
                break
            name += part
            if fold(name[-1].text) in LEGAL_END:
                return reading.text_value(name)
    return None


def is_name(text: str) -> bool:
    return ":" not in text and not any(c.isdigit() for c in text)
