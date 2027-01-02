"""Müşterinin tanımlayacağı iki belge türü; fatura şeması ürününkidir."""

from __future__ import annotations

from docflow_contracts.types import DocumentSchema, FieldDefinition, TableDefinition


def questions(*rows: tuple[str, str, str]) -> list[FieldDefinition]:
    return [
        FieldDefinition.model_validate(
            {"name": name, "type": kind, "required": True, "description": text}
        )
        for name, kind, text in rows
    ]


def schema(
    name: str, fields: list[FieldDefinition], tables: list[TableDefinition]
) -> DocumentSchema:
    return DocumentSchema(
        name=name, version=1, document_type=name, fields=fields, tables=tables, rules=[]
    )


WAYBILL_FIELDS = questions(
    ("irsaliye_no", "string", "Sevk irsaliyesinin numarası"),
    ("duzenleme_tarihi", "date", "İrsaliyenin düzenlendiği tarih"),
    ("sevk_tarihi", "date", "Malın yola çıktığı tarih"),
    ("gonderen", "string", "Malı gönderen firmanın unvanı"),
    ("gonderen_vergi_no", "string", "Gönderen firmanın vergi numarası"),
    ("alici", "string", "Malı teslim alacak firmanın unvanı"),
    ("alici_vergi_no", "string", "Alıcı firmanın vergi numarası"),
    ("tasiyici", "string", "Taşıma işini yapan nakliye firması"),
    ("plaka", "string", "Çekici veya araç plakası"),
    ("sofor", "string", "Aracı kullanan kişinin adı soyadı"),
    ("siparis_no", "string", "Alıcının sipariş numarası"),
)
GOODS = questions(
    ("kod", "string", "Malın kodu"),
    ("ad", "string", "Malın adı"),
    ("miktar", "decimal", "Sevk edilen miktar"),
    ("birim", "string", "Ölçü birimi"),
)
WAYBILL = schema(
    "irsaliye",
    WAYBILL_FIELDS,
    [
        TableDefinition(
            name="kalemler", required=True, description="Sevk edilen mallar", columns=GOODS
        )
    ],
)
FORM_FIELDS = questions(
    ("basvuru_no", "string", "Başvurunun numarası"),
    ("basvuru_tarihi", "date", "Başvurunun yapıldığı tarih"),
    ("sube", "string", "Başvurunun alındığı şube"),
    ("ad_soyad", "string", "Başvuru sahibinin adı soyadı"),
    ("kimlik_no", "string", "Başvuru sahibinin kimlik numarası"),
    ("dogum_tarihi", "date", "Başvuru sahibinin doğum tarihi"),
    ("telefon", "string", "Başvuru sahibinin cep telefonu"),
    ("adres", "string", "Başvuru sahibinin ev adresi"),
    ("hesap_turu", "string", "İşaretlenen hesap türü"),
    ("aylik_gelir", "decimal", "Başvuru sahibinin aylık geliri"),
    ("kefil_ad_soyad", "string", "Kefilin adı soyadı"),
    ("kefil_kimlik_no", "string", "Kefilin kimlik numarası"),
)
FORM = schema("basvuru_formu", FORM_FIELDS, [])
