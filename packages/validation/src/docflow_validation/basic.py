"""Her belge türünde geçerli kurallar (zorunlu alan, kanıt, biçim) ve türün kendi kuralları.

Şemanın istediği ama bakılmayan veya eksik değer yüzünden bakılamayan kurallar `unchecked_rules`
içinde açıkça bildirilir.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from datetime import date

from docflow_contracts.layers import ExtractionInvalid
from docflow_contracts.types import (
    DocumentSchema,
    Extraction,
    FieldDefinition,
    FieldValue,
    ReasonCode,
    ValidatedExtraction,
    ValidatedField,
    ValueType,
)

from docflow_validation import invoice
from docflow_validation.rules import CodeRule, OwnRule, Rule, Verdict

BY_TYPE: dict[str, dict[ReasonCode, Rule]] = {"invoice": invoice.RULES}
OWN_BY_TYPE: dict[str, dict[ReasonCode, OwnRule]] = {"invoice": invoice.OWN_RULES}
CODES_BY_TYPE: dict[str, dict[ReasonCode, CodeRule]] = {"invoice": invoice.CODE_RULES}
CHECKED = ("REQUIRED_FIELD_MISSING", "EVIDENCE_MISSING", "INVALID_FORMAT")
# Her çalışmada yeniden belirlenen nedenler; kalanı önceki katmanlardan gelir ve korunur.
VALIDATOR_REASONS = frozenset(
    {
        "REVIEW_REQUIRED_BY_POLICY",
        *CHECKED,
        *(
            code
            for rules in (BY_TYPE, OWN_BY_TYPE, CODES_BY_TYPE)
            for t in rules
            for code in rules[t]
        ),
    }
)


def rules_for(document_type: str) -> frozenset[str]:
    """Şemanın isteyebileceği kurallar."""
    return frozenset(
        {*CHECKED, *BY_TYPE.get(document_type, {}), *CODES_BY_TYPE.get(document_type, {})}
    )


def has_format(value: str | int | bool, value_type: ValueType) -> bool:
    match value_type:
        case "boolean":
            return isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
    if not isinstance(value, str):
        return False
    match value_type:
        case "string":
            return value.strip() != ""
        case "decimal":
            return re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value, re.ASCII) is not None
        case "currency":
            return re.fullmatch(r"[A-Z]{3}", value) is not None
        case "date":
            try:
                return date.fromisoformat(value).isoformat() == value
            except ValueError:
                return False


class BasicValidator:
    version = "rules-4"

    def validate(
        self,
        extraction: Extraction,
        schema: DocumentSchema,
        own_ids: Collection[str] = (),
        codes: Collection[str] = (),
    ) -> ValidatedExtraction:
        tables = {table.name: table for table in schema.tables}
        if unknown := extraction.tables.keys() - tables.keys():
            raise ExtractionInvalid(f"şemada olmayan tablo sayısı: {len(unknown)}")
        # Doğrulanmadan onay yok: her belgeyi kişi inceler (DEC-14).
        reasons: list[ReasonCode] = ["REVIEW_REQUIRED_BY_POLICY"]
        fields = self._row(extraction.fields, schema.fields, schema.rules)
        checked = set(CHECKED)
        verdicts: dict[ReasonCode, Verdict] = {
            code: rule(extraction)
            for code, rule in BY_TYPE.get(schema.document_type, {}).items()
            if code in schema.rules
        }
        for code, code_rule in CODES_BY_TYPE.get(schema.document_type, {}).items():
            if code in schema.rules:
                verdicts[code] = code_rule(extraction, codes)
        for code, own_rule in OWN_BY_TYPE.get(schema.document_type, {}).items():
            verdicts[code] = own_rule(extraction, own_ids)
        for code, verdict in verdicts.items():
            if verdict.checked:
                checked.add(code)
            for name in fields.keys() & verdict.fields:
                cell = fields[name]
                fields[name] = cell.model_copy(update={"codes": [*cell.codes, code]})
        rows = {
            name: [
                self._row(row, table.columns, schema.rules)
                for row in extraction.tables.get(name, [])
            ]
            for name, table in tables.items()
        }
        for code, verdict in verdicts.items():
            for table_name, index, column in verdict.cells:
                row = rows[table_name][index]
                row[column] = row[column].model_copy(update={"codes": [*row[column].codes, code]})
        found = [cell.codes for cell in fields.values()]
        found += [cell.codes for table in rows.values() for row in table for cell in row.values()]
        if "REQUIRED_FIELD_MISSING" in schema.rules:
            found += [
                ["REQUIRED_FIELD_MISSING"]
                for t in tables.values()
                if t.required and not rows[t.name]
            ]
        for marks in [*found, extraction.reasons]:
            reasons += [code for code in marks if code not in reasons]
        return ValidatedExtraction(
            fields=fields,
            tables=rows,
            reasons=reasons,
            unchecked_rules=[rule for rule in schema.rules if rule not in checked],
        )

    def _row(
        self, given: Mapping[str, FieldValue], columns: list[FieldDefinition], rules: list[str]
    ) -> dict[str, ValidatedField]:
        """Şemadaki bütün alanları döner; çıkarıcının söylemediği alan açıkça eksiktir."""
        if unknown := given.keys() - {column.name for column in columns}:
            raise ExtractionInvalid(f"şemada olmayan alan sayısı: {len(unknown)}")
        return {
            column.name: self._field(
                given.get(column.name, FieldValue.missing("extraction_failed")), column, rules
            )
            for column in columns
        }

    def _field(
        self, field: FieldValue, definition: FieldDefinition, rules: list[str]
    ) -> ValidatedField:
        codes: list[ReasonCode] = []
        if field.value is None:
            if definition.required:
                codes.append("REQUIRED_FIELD_MISSING")
        else:
            if not has_format(field.value, definition.type):
                codes.append("INVALID_FORMAT")
            if definition.critical and field.evidence is None:
                codes.append("EVIDENCE_MISSING")
        return ValidatedField(
            value_type=definition.type, field=field, codes=[code for code in codes if code in rules]
        )
