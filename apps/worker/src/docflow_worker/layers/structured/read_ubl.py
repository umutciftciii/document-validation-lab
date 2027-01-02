"""Yalıtılmış süreçte çalışır: UBL-TR e-Fatura XML'inden fatura alanlarını okur.

Değer yalnızca standarttaki yerinden alınır; yeri boş, çift veya biçimi bozuksa alan nedeniyle boş
kalır. Mali mühür doğrulanmaz, dosyaya gömülü tasarım (XSLT) çalıştırılmaz. DTD içeren dosya
reddedilir: varlık genişletme ve dış dosya okuma yolu kapalıdır. Çağıran `ubl.py`.
"""

from __future__ import annotations

import encodings.cp1254
import encodings.iso8859_9  # noqa: F401  süreç kapandıktan sonra yüklenemez
import json
import re
import sys
from dataclasses import dataclass, field
from typing import Any
from xml.parsers import expat

from docflow_worker.errors import DocumentError
from docflow_worker.inspect_file import limit_resources
from docflow_worker.sandbox import seal

UBL = "urn:oasis:names:specification:ubl:schema:xsd:"
CAC, CBC = f"{UBL}CommonAggregateComponents-2 ", f"{UBL}CommonBasicComponents-2 "
INVOICE = f"{UBL}Invoice-2 Invoice"

MAX_ELEMENTS = 300_000
MAX_DEPTH = 40
MAX_LINES = 2000
MAX_TEXT = 4000  # daha uzun içerik (ör. gömülü tasarım) saklanmaz
EXCERPT = 500

type Cell = dict[str, Any]


@dataclass
class Node:
    name: str
    attributes: dict[str, str]
    children: list[Node] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    size: int = 0

    @property
    def text(self) -> str:
        return " ".join("".join(self.parts).split()) if self.size <= MAX_TEXT else ""

    def all(self, *path: str) -> list[Node]:
        """`cac:` ve `cbc:` ön ekleri ad alanını gösterir; dosyanın kendi ön ekleri önemsizdir."""
        found = [self]
        for step in path:
            prefix, _, local = step.partition(":")
            name = {"cac": CAC, "cbc": CBC}[prefix] + local
            found = [child for node in found for child in node.children if child.name == name]
        return found


def parse(content: bytes) -> Node:
    top = Node("", {})
    stack, count = [top], 0

    def start(name: str, attributes: dict[str, str]) -> None:
        nonlocal count
        count += 1
        if count > MAX_ELEMENTS or len(stack) > MAX_DEPTH:
            raise DocumentError("DOCUMENT_REJECTED")
        node = Node(name, attributes)
        stack[-1].children.append(node)
        stack.append(node)

    def end(_: str) -> None:
        stack.pop()

    def characters(text: str) -> None:
        node = stack[-1]
        node.size += len(text)
        if node.size <= MAX_TEXT:
            node.parts.append(text)

    def refuse(*_: object) -> None:
        raise DocumentError("DOCUMENT_REJECTED")

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = refuse
    parser.EntityDeclHandler = refuse
    try:
        parser.Parse(content, True)
    except (expat.ExpatError, ValueError, LookupError) as error:
        raise DocumentError("DOCUMENT_REJECTED") from error
    return top.children[0]


def missing(reason: str, raw: str | None = None) -> Cell:
    return {"value": None, "raw_value": raw, "missing_reason": reason}


def found(value: str, raw: str, where: str) -> Cell:
    excerpt = f"{where}: {raw}"[:EXCERPT]
    evidence = {"source": "structured", "page": None, "bbox": None, "excerpt": excerpt}
    return {"value": value, "raw_value": raw, "missing_reason": None, "evidence": evidence}


def text(node: Node, *path: str) -> Cell:
    """Yerinde tek bir dolu değer varsa odur; iki ayrı değer varsa hangisi olduğu bilinmez."""
    nodes = [item for item in node.all(*path) if item.text]
    if len(nodes) == 1:
        return found(nodes[0].text, nodes[0].text, "/".join(path))
    return missing("extraction_failed" if nodes or node.all(*path) else "not_found")


def number(raw: str) -> str | None:
    match = re.fullmatch(r"([+-]?)(\d{1,30})(?:\.(\d{0,30}))?", raw, re.ASCII)
    if match is None:
        return None
    sign, whole, fraction = match[1], match[2].lstrip("0") or "0", match[3] or ""
    # Dosyalar 12.50000000 yazar: ikinci basamaktan sonraki sıfırlar değeri değiştirmez.
    fraction = fraction[:2] + fraction[2:].rstrip("0")
    value = f"{whole}.{fraction}" if fraction else whole
    return f"-{value}" if sign == "-" and value.strip("0.") else value


def decimal(node: Node, *path: str, currency: str | None = None) -> Cell:
    """`currency` verilirse tutar belgenin para biriminde olmalıdır."""
    cell = text(node, *path)
    if cell["value"] is None:
        return cell
    value = number(cell["value"])
    item = next(item for item in node.all(*path) if item.text)
    if value is None or (currency is not None and item.attributes.get("currencyID") != currency):
        return missing("extraction_failed", cell["raw_value"])
    return cell | {"value": value}


def total(root: Node, *path: str, currency: str) -> Cell:
    """Vergi türleri ayrı toplamlarda durabilir; hepsi okunabiliyorsa toplanır."""
    *above, last = path
    cells = [decimal(part, last, currency=currency) for part in root.all(*above)]
    if not cells:
        return missing("not_found")
    values = [cell["value"] for cell in cells]
    raw = " + ".join(cell["raw_value"] or "?" for cell in cells)
    if None in values:
        return missing("extraction_failed", raw)
    return found(add(values), raw, "/".join(path))


def add(values: list[str]) -> str:
    places = max(len(value.partition(".")[2]) for value in values)
    whole = 0
    for value in values:
        head, _, tail = value.removeprefix("-").partition(".")
        amount = int(head + tail.ljust(places, "0"))
        whole += -amount if value.startswith("-") else amount
    digits = str(abs(whole)).rjust(places + 1, "0")
    text = f"{digits[:-places]}.{digits[-places:]}" if places else digits
    return f"-{text}" if whole < 0 else text


def before_withholding(fields: dict[str, Cell]) -> Cell:
    """Tevkifatlı faturada vergi toplamı kimi dosyada tevkifat düşülmeden, kimi dosyada düşülerek
    yazılır (GİB örnekleri ikincisidir). Şema birincisini ister; hangisi olduğunu toplam söyler.
    """
    tax, withheld = fields["tax_total"], fields["withholding_total"]
    subtotal, whole = fields["subtotal"]["value"], fields["total"]["value"]
    if None in (tax["value"], withheld["value"], subtotal, whole):
        return tax
    gross = add([tax["value"], withheld["value"]])
    if same(add([subtotal, tax["value"]]), whole) or not same(add([subtotal, gross]), whole):
        return tax
    raw = f"{tax['raw_value']} + {withheld['raw_value']}"
    return found(gross, raw, "cac:TaxTotal + cac:WithholdingTaxTotal")


def same(one: str, other: str) -> bool:
    return not add([one, f"-{other}"]).strip("-0.")


def supplier(root: Node) -> tuple[Cell, Cell]:
    party = root.all("cac:AccountingSupplierParty", "cac:Party")
    if len(party) != 1:
        reason = "extraction_failed" if party else "not_found"
        return missing(reason), missing(reason)
    name = text(party[0], "cac:PartyName", "cbc:Name")
    if not any(item.text for item in party[0].all("cac:PartyName", "cbc:Name")):
        name = person(party[0]) or name
    for scheme in ("VKN", "TCKN"):
        ids = {
            item.text
            for item in party[0].all("cac:PartyIdentification", "cbc:ID")
            if item.attributes.get("schemeID", "").upper() == scheme and item.text
        }
        if len(ids) == 1:
            value = ids.pop()
            return name, found(value, value, f"cac:PartyIdentification/cbc:ID[{scheme}]")
        if ids:
            return name, missing("extraction_failed")
    return name, missing("not_found")


def person(party: Node) -> Cell | None:
    """Şahıs satıcının unvanı yerine adı ve soyadı yazılır."""
    parts = [
        text(party, "cac:Person", f"cbc:{part}")["value"]
        for part in ("FirstName", "MiddleName", "FamilyName")
    ]
    if parts[0] is None or parts[2] is None:
        return None
    name = " ".join(part for part in parts if part)
    return found(name, name, "cac:Person")


def day(root: Node) -> Cell:
    cell = text(root, "cbc:IssueDate")
    if cell["value"] is None:
        return cell
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(Z|[+-]\d{2}:\d{2})?", cell["value"], re.ASCII)
    return cell | {"value": match[1]} if match else missing("extraction_failed", cell["raw_value"])


def line(item: Node, currency: str) -> dict[str, Cell]:
    description = text(item, "cac:Item", "cbc:Name")
    if description["value"] is None:
        description = text(item, "cac:Item", "cbc:Description")
    return {
        "description": description,
        "quantity": decimal(item, "cbc:InvoicedQuantity"),
        "unit_price": decimal(item, "cac:Price", "cbc:PriceAmount", currency=currency),
        "line_total": decimal(item, "cbc:LineExtensionAmount", currency=currency),
    }


def invoice(root: Node) -> dict[str, Any]:
    currency = text(root, "cbc:DocumentCurrencyCode")
    code = currency["value"] or ""
    amounts = {
        "subtotal": "cbc:TaxExclusiveAmount",
        "total": "cbc:TaxInclusiveAmount",
        "payable_total": "cbc:PayableAmount",
    }
    lines = root.all("cac:InvoiceLine")
    if len(lines) > MAX_LINES:
        raise DocumentError("DOCUMENT_REJECTED")  # eksik kalemle sonuç verilmez
    name, tax_id = supplier(root)
    withheld = total(root, "cac:WithholdingTaxTotal", "cbc:TaxAmount", currency=code)
    if withheld["missing_reason"] == "not_found":
        withheld = missing("not_applicable")
    fields = {
        "supplier_name": name,
        "supplier_tax_id": tax_id,
        "invoice_number": text(root, "cbc:ID"),
        "issue_date": day(root),
        "currency": currency,
        "tax_total": total(root, "cac:TaxTotal", "cbc:TaxAmount", currency=code),
        "withholding_total": withheld,
    }
    for field_name, element in amounts.items():
        fields[field_name] = decimal(root, "cac:LegalMonetaryTotal", element, currency=code)
    fields["tax_total"] = before_withholding(fields)
    return {"fields": fields, "tables": {"line_items": [line(item, code) for item in lines]}}


def read(content: bytes) -> dict[str, Any]:
    root = parse(content)
    if root.name == INVOICE:
        return {"document_type": "invoice", **invoice(root)}
    if root.name.startswith(UBL):
        return {"document_type": "other", "fields": {}, "tables": {}}  # ör. e-İrsaliye
    raise DocumentError("DOCUMENT_UNSUPPORTED")


def main() -> None:
    limit_resources()
    seal()
    body = b""
    result: dict[str, object] = {}
    try:
        body = json.dumps(read(sys.stdin.buffer.read())).encode()
    except DocumentError as error:
        result = {"error": error.code}
    except MemoryError:
        result = {"error": "DOCUMENT_REJECTED"}
    sys.stdout.buffer.write(json.dumps(result).encode() + b"\n" + body)


if __name__ == "__main__":
    main()
