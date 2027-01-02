"""Aynı biçimli iki değer, örnek belgedeki yerlerine göre ayrılır."""

from __future__ import annotations

from docflow_contracts.types import DocumentSchema, Example, FieldValue
from docflow_worker.layers.extraction.places import settled

SCHEMA = DocumentSchema.model_validate(
    {
        "name": "form",
        "version": 1,
        "document_type": "form",
        "fields": [
            {"name": name, "type": "string", "required": False}
            for name in ("telefon", "sofor", "vkn", "hesap")
        ],
        "tables": [],
        "rules": [],
    }
)


def form(phone: str, other: str, driver: str, keeper: str, tax_id: str, marks: str = "☒☐") -> str:
    return "\n".join(
        (
            "  KART BAŞVURUSU",
            "  1 KART SAHİBİ                     2 KEFİL",
            f"  {driver}                       {keeper}",
            f"  03.08.2003                        {other}",
            f"  {phone}",
            "  Kaptan",
            f"  {driver}",
            "  Depo Sorumlusu",
            f"  {keeper}",
            f"  SAYIN  VKN: {tax_id}",
            "  Hesap",
            f"  {marks[0]} Vadeli   {marks[1]} Vadesiz",
        )
    )


EXAMPLE = Example(
    layout=form("0500 000 11 22", "0500 000 33 44", "Defne Taslak", "Kuzey Misal", "0011223344"),
    fields={
        name: FieldValue(value=value, raw_value=value)
        for name, value in {
            "telefon": "0500 000 11 22",
            "vkn": "0011223344",
            "hesap": "Vadeli",
        }.items()
    },
    tables={},
)
LAYOUT = form(
    "0500 000 55 66", "0500 000 77 88", "Çağrı Kurmacı", "Şule Hayalî", "0099887766", "☐☒"
)


def settle(layout: str = LAYOUT, **answer: object) -> dict[str, object]:
    return settled(answer, layout, EXAMPLE, SCHEMA)


def test_value_of_the_other_person_is_replaced() -> None:
    assert settle(telefon="0500 000 77 88") == {"telefon": "0500 000 55 66"}


def test_right_answer_and_empty_answer_stay() -> None:
    assert settle(telefon="0500 000 55 66") == {"telefon": "0500 000 55 66"}
    assert settle(telefon=None) == {"telefon": None}


def test_misread_heading_still_shows_the_place() -> None:
    layout = LAYOUT.replace("KART SAHİBİ", "KART SAHiBl")
    assert settle(layout, telefon="0500 000 77 88") == {"telefon": "0500 000 55 66"}


def test_answer_stays_when_the_place_holds_no_such_value() -> None:
    layout = LAYOUT.replace("0500 000 55 66", "yok")
    assert settle(layout, telefon="0500 000 77 88") == {"telefon": "0500 000 77 88"}


def test_label_glued_to_its_value_is_still_a_label() -> None:
    """Dar aralıkta etiket ile değer tek parça olur; etiket değere katılmaz."""
    wide = "  kime   Defne Taslak\n  veren   Kuzey Misal"
    tight = "  kime Çağrı Kurmacı\n  veren Şule Hayalî"
    shown = Example(layout=wide, fields={"sofor": FieldValue(value="Defne Taslak")}, tables={})
    for answer in ("Çağrı Kurmacı", "Şule Hayalî"):
        assert settled({"sofor": answer}, tight, shown, SCHEMA) == {"sofor": "Çağrı Kurmacı"}


def test_order_decides_between_values_under_one_heading() -> None:
    def company(name: str, town: str, other: str) -> str:
        return f"  Teslim Alacak          Yükleyen\n  {name}        {other}\n  {town}"

    shown = Example(
        layout=company("Masalköy Un", "Nilüfer", "Olmayan Ada"),
        fields={"sofor": FieldValue(value="Masalköy Un")},
        tables={},
    )
    layout = company("Kurgu Plastik", "Bornova", "Olmayan Ada")
    answer = settled({"sofor": "Olmayan Ada"}, layout, shown, SCHEMA)
    assert answer == {"sofor": "Kurgu Plastik"}


def test_wrapped_value_of_the_example_is_found() -> None:
    shown = Example(
        layout="  Alan              Veren\n  Düşçınarı Orman   Olmayan Ada\n  Ürünleri A.Ş.",
        fields={"sofor": FieldValue(value="Düşçınarı Orman Ürünleri A.Ş.")},
        tables={},
    )
    layout = "  Alan              Veren\n  Kurgu Plastik     Olmayan Ada"
    answer = settled({"sofor": "Olmayan Ada"}, layout, shown, SCHEMA)
    assert answer == {"sofor": "Kurgu Plastik"}


def test_value_of_another_kind_is_replaced_even_in_the_right_place() -> None:
    assert settle(telefon="03.08.2003") == {"telefon": "0500 000 55 66"}


def test_marked_choice_is_not_moved() -> None:
    assert settle(hesap="Vadesiz") == {"hesap": "Vadesiz"}


def test_repeated_value_in_the_example_decides_nothing() -> None:
    fields = EXAMPLE.fields | {"sofor": FieldValue(value="Defne Taslak")}
    shown = EXAMPLE.model_copy(update={"fields": fields})
    answer = {"sofor": "Şule Hayalî"}
    assert settled(answer, LAYOUT, shown, SCHEMA) == answer


def test_very_long_document_is_left_alone() -> None:
    layout = LAYOUT + "\n" + "\n".join(f"satır {n}" for n in range(500))
    assert settle(layout, telefon="0500 000 77 88") == {"telefon": "0500 000 77 88"}
