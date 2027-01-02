"""Model düzeni okur, konum ve aritmetik satırları tamamlar ve toplamları denetler."""

from __future__ import annotations

from collections.abc import Collection, Mapping

from docflow_contracts.types import DocumentSchema, DocumentText, Extraction

from docflow_worker.layers.extraction import invoice
from docflow_worker.layers.extraction.grounding import ground
from docflow_worker.layers.extraction.reading import WIDE_GAP, Reading
from docflow_worker.layers.extraction.rows import complete, finish_text, settle_cells

COLUMNS = 120


def layout_text(reading: Reading, skip: Collection[int] = ()) -> str:
    """Kelimeler sayfadaki yerlerinde duran düz metin; model sütunları boşluklardan görür."""
    out: list[str] = []
    page = 0
    many = reading.lines and reading.lines[-1][0].page != reading.lines[0][0].page
    for index, line in enumerate(reading.lines):
        if index in skip:
            continue
        if many and line[0].page != page:
            page = line[0].page
            out.append(f"--- {page} ---")
        text = " " * int(line[0].box[0] * COLUMNS)
        end = None
        for token in line:
            if end is not None:
                wide = token.box[0] - end >= WIDE_GAP * token.height
                text += " " * max(3, int(token.box[0] * COLUMNS) - len(text)) if wide else " "
            text += token.text
            end = token.box[2]
        out.append(text)
    return "\n".join(out)


def prompt_text(text: DocumentText, schema: DocumentSchema) -> str:
    reading = Reading(text)
    return layout_text(reading, invoice.middle_rows(reading) if invoice.applies(schema) else ())


def assemble(
    answer: Mapping[str, object],
    text: DocumentText,
    schema: DocumentSchema,
    own_ids: Collection[str] = (),
) -> Extraction:
    reading = Reading(text)
    result = ground(answer, reading, schema)
    if invoice.applies(schema):
        invoice.settle_header(answer, result, reading, own_ids)
        invoice.settle_amounts(result, reading)
    proven = {invoice.TABLE: invoice.balanced_rows(reading)} if invoice.applies(schema) else {}
    for table in schema.tables:
        finish_text(result.lines[table.name], result.tables[table.name], reading, table)
        found = complete(
            result.lines[table.name],
            result.tables[table.name],
            reading,
            table,
            proven.get(table.name, ()),
        )
        result.lines[table.name] = [line for line, _ in found]
        found = settle_cells([line for line, _ in found], [row for _, row in found], reading, table)
        result.lines[table.name] = [line for line, _ in found]
        result.tables[table.name] = [row for _, row in found]
    if invoice.applies(schema):
        invoice.settle_totals(result, reading)
    return result.extraction()
