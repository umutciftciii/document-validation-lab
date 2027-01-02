"""Örnekle okunan tabloda, alt satıra taşan yazıyı ait olduğu satıra katar.

Model `PASLANMAZ DİRSEK 90°` altındaki `DN50`yi ayrı satır sayabilir. Örnek belgenin her satırında
en az iki hücre doluyken tek hücresi dolu satır, bitişik olduğu satırın devamıdır.
"""

from __future__ import annotations

from collections.abc import Sequence

from docflow_contracts.types import FieldValue, TableDefinition

type Row = dict[str, FieldValue]

ADJACENT = 0.6  # satır yüksekliğinin katı; tablo satırlarının arası daha geniştir


def filled(row: Row) -> list[str]:
    return [name for name, cell in row.items() if cell.value is not None]


def gap(above: FieldValue, below: FieldValue) -> float | None:
    """İki yazı arasındaki boşluk, satır yüksekliği cinsinden. None: alt alta değiller."""
    one, two = above.evidence, below.evidence
    if one is None or two is None or one.page != two.page or not one.bbox or not two.bbox:
        return None
    if one.bbox[2] < two.bbox[0] or two.bbox[2] < one.bbox[0]:
        return None
    height = two.bbox[3] - two.bbox[1]
    return (two.bbox[1] - one.bbox[3]) / height if height > 0 else None


def joined(above: FieldValue, below: FieldValue) -> FieldValue:
    """Kanıtın kutusu iki satırı da çevreler."""
    one, two = above.evidence, below.evidence
    evidence = one
    if one and two and one.bbox and two.bbox:
        box = (
            min(one.bbox[0], two.bbox[0]),
            one.bbox[1],
            max(one.bbox[2], two.bbox[2]),
            two.bbox[3],
        )
        raw = f"{one.excerpt} {two.excerpt}"[:500]
        evidence = one.model_copy(update={"bbox": box, "excerpt": raw})
    return above.model_copy(
        update={
            "value": f"{above.value} {below.value}",
            "raw_value": f"{above.raw_value} {below.raw_value}"[:500],
            "evidence": evidence,
        }
    )


def merged(rows: Sequence[Row], shown: Sequence[Row], table: TableDefinition) -> list[Row]:
    """`shown`: örneğin satırları; değerleri değil, yalnızca doluluğu kullanılır."""
    result = [dict(row) for row in rows]
    if not shown or any(len(filled(row)) < 2 for row in shown):
        return result
    texts = {column.name for column in table.columns if column.type == "string"}
    index = 0
    while index < len(result):
        names = filled(result[index])
        if len(names) != 1 or names[0] not in texts:
            index += 1
            continue
        name = names[0]
        cell = result[index][name]
        before = result[index - 1][name] if index else None
        after = result[index + 1][name] if index + 1 < len(result) else None
        over = gap(before, cell) if before and before.value is not None else None
        under = gap(cell, after) if after and after.value is not None else None
        near = min((g for g in (over, under) if g is not None), default=None)
        if near is None or near > ADJACENT:
            index += 1
            continue
        if before is not None and near == over:
            result[index - 1][name] = joined(before, cell)
        elif after is not None:
            result[index + 1][name] = joined(cell, after)
        del result[index]
    return result
