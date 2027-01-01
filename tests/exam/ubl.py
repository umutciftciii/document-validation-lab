"""Uydurma bir faturayı UBL-TR 1.2 e-Fatura XML'ine çevirir. Üçüncü sınav seti için."""

from __future__ import annotations

from decimal import Decimal
from random import Random
from uuid import UUID
from xml.sax.saxutils import escape

from tests.samples.invoices import Invoice

NAMESPACES = (
    'xmlns="urn:oasis:names:specification:ubl:schema:xsd:Invoice-2" '
    'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
    'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2" '
    'xmlns:ext="urn:oasis:names:specification:ubl:schema:xsd:CommonExtensionComponents-2"'
)
CITIES = (("Kızılay", "Ankara"), ("Nilüfer", "Bursa"), ("Bornova", "İzmir"), ("Gebze", "Kocaeli"))
OFFICES = ("KURGUTEPE", "ÖRNEKOVA", "MASALHİSAR", "DENEMELİ", "HAYALKENT KURUMLAR")
UNITS = ("C62", "C62", "NIU", "KGM", "HUR", "MTR", "BX")


def party(rng: Random, kind: str, name: str, number: str) -> str:
    district, city = rng.choice(CITIES)
    phone = f"0312 000 {rng.randint(10, 99)} {rng.randint(10, 99)}"
    registry = ""
    if kind == "AccountingSupplierParty":
        registry = (
            '<cac:PartyIdentification><cbc:ID schemeID="MERSISNO">'
            f"0{rng.randint(10**14, 10**15 - 1)}"
            "</cbc:ID></cac:PartyIdentification><cac:PartyIdentification>"
            f'<cbc:ID schemeID="TICARETSICILNO">{rng.randint(10_000, 999_999)}</cbc:ID>'
            "</cac:PartyIdentification>"
        )
    return f"""<cac:{kind}><cac:Party>
<cbc:WebsiteURI>www.ornek.invalid</cbc:WebsiteURI>
<cac:PartyIdentification><cbc:ID schemeID="VKN">{number}</cbc:ID></cac:PartyIdentification>
{registry}
<cac:PartyName><cbc:Name>{escape(name)}</cbc:Name></cac:PartyName>
<cac:PostalAddress><cbc:StreetName>Uydurma Mah. {rng.randint(1, 99)}. Cadde</cbc:StreetName>
<cbc:BuildingNumber>{rng.randint(1, 200)}</cbc:BuildingNumber>
<cbc:CitySubdivisionName>{district}</cbc:CitySubdivisionName><cbc:CityName>{city}</cbc:CityName>
<cbc:PostalZone>00{rng.randint(100, 999)}</cbc:PostalZone>
<cac:Country><cbc:Name>Türkiye</cbc:Name></cac:Country></cac:PostalAddress>
<cac:PartyTaxScheme><cac:TaxScheme><cbc:Name>{rng.choice(OFFICES)}</cbc:Name></cac:TaxScheme>
</cac:PartyTaxScheme>
<cac:Contact><cbc:Telephone>{phone}</cbc:Telephone><cbc:Telefax>{phone}</cbc:Telefax>
<cbc:ElectronicMail>bilgi@ornek.invalid</cbc:ElectronicMail></cac:Contact>
</cac:Party></cac:{kind}>"""


def tax(rate: int, base: Decimal, amount: Decimal, currency: str) -> str:
    return f"""<cac:TaxSubtotal>
<cbc:TaxableAmount currencyID="{currency}">{base}</cbc:TaxableAmount>
<cbc:TaxAmount currencyID="{currency}">{amount}</cbc:TaxAmount>
<cbc:CalculationSequenceNumeric>1</cbc:CalculationSequenceNumeric><cbc:Percent>{rate}</cbc:Percent>
<cac:TaxCategory><cac:TaxScheme><cbc:Name>KDV</cbc:Name><cbc:TaxTypeCode>0015</cbc:TaxTypeCode>
</cac:TaxScheme></cac:TaxCategory></cac:TaxSubtotal>"""


def invoice_xml(rng: Random, invoice: Invoice) -> str:
    """Bütün alanlar doludur; hangisinin basılacağını belgenin tasarımı belirler."""
    assert invoice.number is not None
    assert invoice.issue_date is not None
    assert invoice.supplier_tax_id is not None
    money = f'currencyID="{invoice.currency}"'
    lines = []
    for index, line in enumerate(invoice.lines, 1):
        vat = (line.total * line.vat_rate / 100).quantize(Decimal("0.01"))
        allowance = ""
        if line.discount:
            gross = line.total + line.discount
            allowance = (
                "<cac:AllowanceCharge><cbc:ChargeIndicator>false</cbc:ChargeIndicator>"
                f"<cbc:MultiplierFactorNumeric>{(line.discount / gross).quantize(Decimal('0.01'))}"
                f"</cbc:MultiplierFactorNumeric><cbc:Amount {money}>{line.discount}</cbc:Amount>"
                f"<cbc:BaseAmount {money}>{gross}</cbc:BaseAmount></cac:AllowanceCharge>"
            )
        lines.append(f"""<cac:InvoiceLine><cbc:ID>{index}</cbc:ID>
<cbc:InvoicedQuantity unitCode="{rng.choice(UNITS)}">{line.quantity}</cbc:InvoicedQuantity>
<cbc:LineExtensionAmount {money}>{line.total}</cbc:LineExtensionAmount>{allowance}
<cac:TaxTotal><cbc:TaxAmount {money}>{vat}</cbc:TaxAmount>
{tax(line.vat_rate, line.total, vat, invoice.currency)}</cac:TaxTotal>
<cac:Item><cbc:Name>{escape(line.description)}</cbc:Name><cac:SellersItemIdentification>
<cbc:ID>{"ABCDE"[index % 5]}-{2000 + 13 * index}</cbc:ID></cac:SellersItemIdentification></cac:Item>
<cac:Price><cbc:PriceAmount {money}>{line.unit_price}</cbc:PriceAmount></cac:Price>
</cac:InvoiceLine>""")
    bases = {
        rate: sum((x.total for x in invoice.lines if x.vat_rate == rate), Decimal(0))
        for rate, _ in invoice.taxes
    }
    taxes = "".join(tax(rate, bases[rate], vat, invoice.currency) for rate, vat in invoice.taxes)
    withheld = ""
    if invoice.withholding is not None and invoice.withholding_ratio:
        share, whole = map(int, invoice.withholding_ratio.split("/"))
        withheld = f"""<cac:WithholdingTaxTotal>
<cbc:TaxAmount {money}>{invoice.withholding}</cbc:TaxAmount><cac:TaxSubtotal>
<cbc:TaxableAmount {money}>{invoice.tax_total}</cbc:TaxableAmount>
<cbc:TaxAmount {money}>{invoice.withholding}</cbc:TaxAmount>
<cbc:Percent>{100 * share // whole}</cbc:Percent><cac:TaxCategory><cac:TaxScheme>
<cbc:Name>YAPIM İŞLERİ</cbc:Name><cbc:TaxTypeCode>601</cbc:TaxTypeCode></cac:TaxScheme>
</cac:TaxCategory></cac:TaxSubtotal></cac:WithholdingTaxTotal>"""
    rate = ""
    notes = [f"Sipariş No: SP{rng.randint(10_000, 99_999)}"]
    if invoice.currency != "TRY":
        rate = (
            f"<cac:PricingExchangeRate><cbc:SourceCurrencyCode>{invoice.currency}"
            "</cbc:SourceCurrencyCode><cbc:TargetCurrencyCode>TRY</cbc:TargetCurrencyCode>"
            f"<cbc:CalculationRate>4{rng.randint(1, 9)}.{rng.randint(1000, 9999)}"
            "</cbc:CalculationRate></cac:PricingExchangeRate>"
        )
    if invoice.note:
        notes.append(invoice.note)
    return f"""<Invoice {NAMESPACES}>
<cbc:UBLVersionID>2.1</cbc:UBLVersionID><cbc:CustomizationID>TR1.2</cbc:CustomizationID>
<cbc:ProfileID>{rng.choice(("TEMELFATURA", "TICARIFATURA"))}</cbc:ProfileID>
<cbc:ID>{invoice.number}</cbc:ID><cbc:CopyIndicator>false</cbc:CopyIndicator>
<cbc:UUID>{UUID(int=rng.getrandbits(128), version=4)}</cbc:UUID>
<cbc:IssueDate>{invoice.issue_date.isoformat()}</cbc:IssueDate>
<cbc:IssueTime>{rng.randint(8, 18):02d}:{rng.randint(0, 59):02d}:00</cbc:IssueTime>
<cbc:InvoiceTypeCode>{"TEVKIFAT" if withheld else "SATIS"}</cbc:InvoiceTypeCode>
{"".join(f"<cbc:Note>{escape(note)}</cbc:Note>" for note in notes)}
<cbc:DocumentCurrencyCode>{invoice.currency}</cbc:DocumentCurrencyCode>
<cbc:LineCountNumeric>{len(invoice.lines)}</cbc:LineCountNumeric>
<cac:DespatchDocumentReference><cbc:ID>IRS2026{rng.randint(10**8, 10**9 - 1)}</cbc:ID>
<cbc:IssueDate>{invoice.issue_date.isoformat()}</cbc:IssueDate></cac:DespatchDocumentReference>
{party(rng, "AccountingSupplierParty", invoice.supplier_name, invoice.supplier_tax_id)}
{party(rng, "AccountingCustomerParty", invoice.buyer_name, invoice.buyer_tax_id)}{rate}
<cac:TaxTotal><cbc:TaxAmount {money}>{invoice.tax_total}</cbc:TaxAmount>{taxes}</cac:TaxTotal>
{withheld}<cac:LegalMonetaryTotal>
<cbc:LineExtensionAmount {money}>{invoice.subtotal}</cbc:LineExtensionAmount>
<cbc:TaxExclusiveAmount {money}>{invoice.subtotal}</cbc:TaxExclusiveAmount>
<cbc:TaxInclusiveAmount {money}>{invoice.total}</cbc:TaxInclusiveAmount>
<cbc:AllowanceTotalAmount {money}>{invoice.discount}</cbc:AllowanceTotalAmount>
<cbc:PayableAmount {money}>{invoice.payable}</cbc:PayableAmount></cac:LegalMonetaryTotal>
{"".join(lines)}</Invoice>"""
