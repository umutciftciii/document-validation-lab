"""e-Fatura XML'i: değerler yerinden okunur, belirsiz değer boş kalır, zararlı dosya reddedilir."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from random import Random
from tempfile import TemporaryFile
from typing import Any

import pytest
from docflow_contracts.layers import StructuredReading
from docflow_contracts.types import DocumentSchema
from docflow_validation.basic import BasicValidator
from docflow_worker.errors import DocumentError
from docflow_worker.layers.structured import read_ubl
from docflow_worker.layers.structured.ubl import UblReader

from tests.exam.ubl import invoice_xml
from tests.samples.invoices import Invoice, Scenario, make_invoice

CONTRACTS = Path(__file__).resolve().parents[3] / "packages" / "contracts"
SCHEMA = DocumentSchema.model_validate_json(
    (CONTRACTS / "schemas" / "invoice.v1.json").read_text(encoding="utf-8")
)
NUMBERS = ("quantity", "unit_price", "line_total")
DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'


SCENARIOS = (
    Scenario("sade"),
    Scenario("iskonto", lines=5, discount=True),
    Scenario("oranlar", lines=6, rates=(1, 10, 20)),
    Scenario("tevkifat", withholding="5/10"),
    Scenario("doviz", currency="EUR"),
    Scenario("uzun", lines=40, long_text=True, injection=True),
)


def sample(scenario: Scenario = SCENARIOS[0]) -> tuple[Invoice, str]:
    rng = Random(5)  # noqa: S311
    invoice = make_invoice(rng, scenario, "tr")
    return invoice, DECLARATION + invoice_xml(rng, invoice)


def read(xml: str | bytes) -> dict[str, Any]:
    content = xml.encode() if isinstance(xml, str) else xml
    return read_ubl.read(content)


def isolated(content: bytes, schema: DocumentSchema = SCHEMA) -> StructuredReading:
    """Üründeki yol: dosya kapalı süreçte ayrıştırılır."""
    with TemporaryFile() as file:
        file.write(content)
        return UblReader().read(file, schema)


def fields(xml: str | bytes) -> dict[str, Any]:
    found: dict[str, Any] = read(xml)["fields"]
    return found


def swap(xml: str, old: str, new: str) -> str:
    """İlk geçtiği yer değişir; deseni bulamayan test sessizce geçmesin."""
    changed, count = re.subn(old, new, xml, count=1, flags=re.DOTALL)
    assert count == 1, old
    return changed


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda scenario: scenario.name)
def test_every_value_is_read(scenario: Scenario) -> None:
    invoice, xml = sample(scenario)
    reading = isolated(xml.encode())
    assert reading.document_type == "invoice"
    got = {key: cell.value for key, cell in reading.extraction.fields.items()}
    texts = ("supplier_name", "supplier_tax_id", "invoice_number", "issue_date", "currency")
    assert invoice.issue_date is not None
    assert [got[key] for key in texts] == [
        " ".join(invoice.supplier_name.split()),
        invoice.supplier_tax_id,
        invoice.number,
        invoice.issue_date.isoformat(),
        invoice.currency,
    ]
    amounts = {
        "subtotal": invoice.subtotal,
        "tax_total": invoice.tax_total,
        "total": invoice.total,
        "payable_total": invoice.payable,
    }
    assert {key: Decimal(str(got[key])) for key in amounts} == amounts
    withheld = reading.extraction.fields["withholding_total"]
    if invoice.withholding is None:
        assert withheld.missing_reason == "not_applicable"
    else:
        assert Decimal(str(withheld.value)) == invoice.withholding
    rows = reading.extraction.tables["line_items"]
    assert [
        (row["description"].value, *(Decimal(str(row[key].value)) for key in NUMBERS))
        for row in rows
    ] == [(x.description, x.quantity, x.unit_price, x.total) for x in invoice.lines]


def test_evidence_names_the_place() -> None:
    invoice, xml = sample()
    cell = fields(xml)["payable_total"]
    assert cell["evidence"] == {
        "source": "structured",
        "page": None,
        "bbox": None,
        "excerpt": f"cac:LegalMonetaryTotal/cbc:PayableAmount: {invoice.payable}",
    }


def test_rules_still_run() -> None:
    """Dosya da yanlış olabilir: tutmayan toplam ve geçersiz numara uyarılır."""
    _, xml = sample()
    wrong = swap(xml, r"(<cbc:PayableAmount[^>]*>)[^<]+", r"\g<1>1.00")
    reading = isolated(wrong.encode())
    result = BasicValidator().validate(reading.extraction, SCHEMA)
    assert "PAYABLE_MISMATCH" in result.reasons
    assert "EVIDENCE_MISSING" not in result.reasons


@pytest.mark.parametrize(
    ("raw", "value"),
    [
        ("12.50000000", "12.50"),
        ("1", "1"),
        ("0.125", "0.125"),
        ("007.10", "7.10"),
        ("+3.", "3"),
        ("-0.00", "0.00"),
        ("-4.5", "-4.5"),
        ("1e3", None),
        ("1,50", None),
        ("1.234,50", None),
        ("NaN", None),
        ("٣", None),
        ("", None),
    ],
)
def test_numbers(raw: str, value: str | None) -> None:
    assert read_ubl.number(raw) == value


def test_taxes_are_added() -> None:
    _, xml = sample()
    start, end = xml.index("<cac:TaxTotal>"), xml.index("</cac:TaxTotal>") + len("</cac:TaxTotal>")
    one = '<cac:TaxTotal><cbc:TaxAmount currencyID="TRY">{}</cbc:TaxAmount></cac:TaxTotal>'
    both = xml[:start] + one.format("10.5") + one.format("0.255") + xml[end:]
    assert fields(both)["tax_total"]["value"] == "10.755"
    unread = xml[:start] + one.format("10.5") + one.format("?") + xml[end:]
    assert fields(unread)["tax_total"]["value"] is None


def test_tax_after_withholding_is_completed() -> None:
    """Gelir İdaresi'nin örnekleri vergi toplamını tevkifat düşülmüş yazar."""
    invoice, xml = sample(Scenario("tevkifat", withholding="5/10"))
    assert invoice.withholding is not None
    assert invoice.withholding > 0
    whole, net = str(invoice.tax_total), str(invoice.tax_total - invoice.withholding)
    assert fields(xml)["tax_total"]["raw_value"] == whole
    pattern = r"(</cac:AccountingCustomerParty>.*?<cac:TaxTotal><cbc:TaxAmount[^>]*>)[^<]+"
    cell = fields(swap(xml, pattern, rf"\g<1>{net}"))["tax_total"]
    assert (cell["value"], cell["raw_value"]) == (whole, f"{net} + {invoice.withholding}")
    # Toplam ikisini de doğrulamıyorsa değer olduğu gibi kalır; uyarıyı doğrulama verir.
    assert fields(swap(xml, pattern, r"\g<1>1.00"))["tax_total"]["value"] == "1.00"


def test_sums_keep_the_sign() -> None:
    assert read_ubl.add(["-0.50", "0.25"]) == "-0.25"
    assert read_ubl.add(["10", "-10.00"]) == "0.00"


@pytest.mark.parametrize(
    ("old", "new", "name", "reason"),
    [
        (r"<cbc:IssueDate>[^<]+", "<cbc:IssueDate>05.12.2026", "issue_date", "extraction_failed"),
        (r"<cbc:IssueDate>.*?</cbc:IssueDate>", "", "issue_date", "not_found"),
        (
            r"(<cbc:PayableAmount) currencyID=\"TRY\"",
            r'\1 currencyID="EUR"',
            "payable_total",
            "extraction_failed",
        ),
        (r"(<cbc:ID>[^<]+</cbc:ID>)", r"\1<cbc:ID>BASKA</cbc:ID>", "invoice_number", None),
        (r'schemeID="VKN"', 'schemeID="MUSTERINO"', "supplier_tax_id", "not_found"),
    ],
)
def test_doubtful_value_stays_empty(old: str, new: str, name: str, reason: str | None) -> None:
    _, xml = sample()
    cell = fields(swap(xml, old, new))[name]
    assert (cell["value"], cell["missing_reason"]) == (None, reason or "extraction_failed")
    assert "evidence" not in cell


def test_person_has_a_name_and_an_id() -> None:
    _, xml = sample()
    xml = swap(xml, r'schemeID="VKN">\d+', 'schemeID="TCKN">10000000146')
    xml = swap(xml, r"<cac:PartyName>.*?</cac:PartyName>", "")
    xml = swap(
        xml,
        r"</cac:Contact>",
        "</cac:Contact><cac:Person><cbc:FirstName>Uydurma</cbc:FirstName>"
        "<cbc:FamilyName>Kişi</cbc:FamilyName></cac:Person>",
    )
    found = fields(xml)
    assert found["supplier_name"]["value"] == "Uydurma Kişi"
    assert found["supplier_tax_id"]["value"] == "10000000146"


def test_prefixes_and_encodings_do_not_matter() -> None:
    _, xml = sample()
    expected = fields(xml)
    renamed = xml.replace("cbc:", "a:").replace("xmlns:cbc", "xmlns:a")
    assert fields(renamed) == expected
    for name in ("ISO-8859-9", "windows-1254"):
        other = xml.replace("UTF-8", name).encode(name)
        reading = isolated(other)  # kapalı süreçte de okunur
        assert (
            reading.extraction.fields["supplier_name"].value == expected["supplier_name"]["value"]
        )


def test_other_document_gives_no_value() -> None:
    _, xml = sample()
    waybill = xml.replace("xsd:Invoice-2", "xsd:DespatchAdvice-2")
    waybill = waybill.replace("<Invoice ", "<DespatchAdvice ")
    waybill = waybill.replace("</Invoice>", "</DespatchAdvice>")
    reading = isolated(waybill.encode())
    assert reading.document_type == "other"
    assert {c.missing_reason for c in reading.extraction.fields.values()} == {"extraction_failed"}


def test_schema_decides_the_fields() -> None:
    """Bilinmeyen veya başka türdeki alan için değer uydurulmaz."""
    definition = SCHEMA.model_dump()
    definition["fields"] = [
        {"name": "total", "type": "string", "required": False},
        {"name": "due_date", "type": "date", "required": False},
        {"name": "currency", "type": "currency", "required": True},
    ]
    definition["tables"] = []
    _, xml = sample()
    reading = isolated(xml.encode(), DocumentSchema.model_validate(definition))
    values = {key: cell.value for key, cell in reading.extraction.fields.items()}
    assert values == {"total": None, "due_date": None, "currency": "TRY"}
    assert reading.extraction.tables == {}


BOMB = (
    '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;">]>'
    "<Invoice>&b;</Invoice>"
)
OUTSIDE = (
    '<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
    "<Invoice>&x;</Invoice>"
)


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (BOMB, "DOCUMENT_REJECTED"),
        (OUTSIDE, "DOCUMENT_REJECTED"),
        ('<?xml version="1.0"?><!DOCTYPE Invoice SYSTEM "http://a.invalid/x"><Invoice/>', None),
        ('<?xml version="1.0"?><Invoice>', "DOCUMENT_REJECTED"),
        ('<?xml version="1.0"?>', "DOCUMENT_REJECTED"),
        ('<?xml version="1.0" encoding="yok-boyle"?><a/>', "DOCUMENT_REJECTED"),
        ('<?xml version="1.0"?>' + "<a>" * 50 + "</a>" * 50, "DOCUMENT_REJECTED"),
        ('<?xml version="1.0"?><html/>', "DOCUMENT_UNSUPPORTED"),
        ('<?xml version="1.0"?><Invoice/>', "DOCUMENT_UNSUPPORTED"),
    ],
)
def test_bad_file_is_refused(content: str, code: str | None) -> None:
    with pytest.raises(DocumentError) as error:
        isolated(content.encode())
    assert error.value.code == (code or "DOCUMENT_REJECTED")


def test_too_many_elements_are_refused() -> None:
    with pytest.raises(DocumentError, match="DOCUMENT_REJECTED"):
        read("<a>" + "<b/>" * read_ubl.MAX_ELEMENTS + "</a>")


def test_too_many_lines_are_not_cut() -> None:
    _, xml = sample()
    extra = "<cac:InvoiceLine/>" * read_ubl.MAX_LINES
    with pytest.raises(DocumentError, match="DOCUMENT_REJECTED"):
        read(xml.replace("</Invoice>", f"{extra}</Invoice>"))


def test_embedded_design_is_ignored() -> None:
    """Gerçek dosyalar tasarımı (XSLT) base64 olarak taşır; çalıştırılmaz ve saklanmaz."""
    _, xml = sample()
    design = (
        "<cac:AdditionalDocumentReference><cbc:ID>1</cbc:ID><cac:Attachment>"
        f"<cbc:EmbeddedDocumentBinaryObject>{'QUJD' * 100_000}</cbc:EmbeddedDocumentBinaryObject>"
        "</cac:Attachment></cac:AdditionalDocumentReference>"
    )
    found = read(xml.replace("</Invoice>", f"{design}</Invoice>"))
    assert found == read(xml)
    assert "QUJD" not in json.dumps(found)
