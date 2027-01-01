"""OpenAPI, çıkarım şeması, örnek JSON'lar ve veri modeli dokümanı birbiriyle uyumlu mu?"""

from __future__ import annotations

import copy
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

import pytest
import yaml
from docflow_contracts import types
from jsonschema import Draft202012Validator, FormatChecker
from openapi_spec_validator import validate
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = ROOT / "packages" / "contracts"
DATA_MODEL = ROOT / "docs" / "03-VERI-MODELI.md"
SPEC: dict[str, Any] = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
SCHEMAS = SPEC["components"]["schemas"]
METHODS = {"get", "post", "put", "patch", "delete"}

EXAMPLES = {
    "result.needs-review.json": "ExtractionResult",
    "result.approved-withholding.json": "ExtractionResult",
    "result.nothing-extracted.json": "ExtractionResult",
    "result.unsupported.json": "ExtractionResult",
    "document.accepted.json": "DocumentAccepted",
    "document.list.json": "Document",
    "error.idempotency.json": "Error",
    "review.approve.json": "ReviewRequest",
    "webhook.approved.json": "WebhookPayload",
    "schema-definition.waybill.json": "DocumentSchemaDefinition",
}
RESULTS = [name for name, schema in EXAMPLES.items() if schema == "ExtractionResult"]


def load(relative: str) -> Any:
    return json.loads((CONTRACTS / relative).read_text(encoding="utf-8"))


def errors(schema_name: str, instance: Any) -> list[str]:
    root = {"$ref": f"#/components/schemas/{schema_name}", "components": SPEC["components"]}
    validator = Draft202012Validator(root, format_checker=FormatChecker())
    return [f"{list(e.path)}: {e.message}" for e in validator.iter_errors(instance)]


def operations() -> list[tuple[str, str, dict[str, Any]]]:
    return [
        (path, method, op)
        for path, item in SPEC["paths"].items()
        for method, op in item.items()
        if method in METHODS
    ]


def cells(result: dict[str, Any]) -> list[dict[str, Any]]:
    table_cells = [c for rows in result["tables"].values() for row in rows for c in row.values()]
    return [*result["fields"].values(), *table_cells]


def test_openapi_is_valid() -> None:
    validate(SPEC)


def test_every_example_is_registered() -> None:
    assert {p.name for p in (CONTRACTS / "examples").glob("*.json")} == set(EXAMPLES)


@pytest.mark.parametrize(("name", "schema"), EXAMPLES.items())
def test_example_matches_schema(name: str, schema: str) -> None:
    payload = load(f"examples/{name}")
    for item in payload.get("items", [payload]):
        assert errors(schema, item) == []


@pytest.mark.parametrize(
    "path", sorted((CONTRACTS / "schemas").glob("*.json")), ids=lambda p: p.name
)
def test_document_schema_definition(path: Path) -> None:
    definition = json.loads(path.read_text(encoding="utf-8"))
    assert errors("DocumentSchemaDefinition", definition) == []
    assert path.name == f"{definition['name']}.v{definition['version']}.json"
    names = [f["name"] for f in definition["fields"]] + [t["name"] for t in definition["tables"]]
    assert len(names) == len(set(names))
    assert set(definition["rules"]) <= set(SCHEMAS["ReasonCode"]["enum"])


@pytest.mark.parametrize("name", RESULTS)
def test_result_covers_its_document_schema(name: str) -> None:
    result = load(f"examples/{name}")
    ref = result["schema"]
    definition = load(f"schemas/{ref['name']}.v{ref['version']}.json")
    if result["document_type"] != definition["document_type"]:
        assert result["fields"] == {}
        assert result["tables"] == {}
        assert "UNSUPPORTED_DOCUMENT_TYPE" in result["reasons"]
        return
    types = {f["name"]: f["type"] for f in definition["fields"]}
    assert {k: v["value_type"] for k, v in result["fields"].items()} == types
    assert set(result["tables"]) == {t["name"] for t in definition["tables"]}
    for table in definition["tables"]:
        columns = {c["name"]: c["type"] for c in table["columns"]}
        for row in result["tables"][table["name"]]:
            assert {k: v["value_type"] for k, v in row.items()} == columns


@pytest.mark.parametrize("name", RESULTS)
def test_result_values_and_reasons(name: str) -> None:
    result = load(f"examples/{name}")
    for cell in cells(result):
        assert cell["validation"]["passed"] is (cell["validation"]["codes"] == [])
        assert set(cell["validation"]["codes"]) <= set(result["reasons"])
        if cell["value"] is not None and cell["value_type"] == "decimal":
            assert re.fullmatch(r"-?\d+(\.\d+)?", cell["value"])
        if cell["value"] is not None and cell["value_type"] == "date":
            date.fromisoformat(cell["value"])


@pytest.mark.parametrize("name", ["result.needs-review.json", "result.approved-withholding.json"])
def test_invoice_arithmetic_matches_reported_reasons(name: str) -> None:
    result = load(f"examples/{name}")
    money = {
        k: Decimal(v["value"] or "0")
        for k, v in result["fields"].items()
        if v["value_type"] == "decimal"
    }
    lines = sum(Decimal(r["line_total"]["value"]) for r in result["tables"]["line_items"])
    broken = {
        "TOTAL_MISMATCH": money["subtotal"] + money["tax_total"] != money["total"],
        "PAYABLE_MISMATCH": money["total"] - money["withholding_total"] != money["payable_total"],
        "LINE_ITEMS_MISMATCH": lines != money["subtotal"],
    }
    assert {code for code, is_broken in broken.items() if is_broken} == set(
        result["reasons"]
    ) & set(broken)


def test_contract_rejects_silent_nulls_and_false_verification() -> None:
    good = load("examples/result.approved-withholding.json")

    silent_null = copy.deepcopy(good)
    silent_null["fields"]["total"]["value"] = None
    assert errors("ExtractionResult", silent_null)

    value_with_reason = copy.deepcopy(good)
    value_with_reason["fields"]["total"]["missing_reason"] = "not_found"
    assert errors("ExtractionResult", value_with_reason)

    unreviewed = copy.deepcopy(good)
    unreviewed["status"] = "needs_review"
    assert errors("ExtractionResult", unreviewed)

    float_money = copy.deepcopy(good)
    float_money["fields"]["total"]["value"] = 1200.5
    assert errors("ExtractionResult", float_money)


def test_review_request_rules() -> None:
    assert errors("ReviewRequest", {"action": "approve"})
    assert errors("ReviewRequest", {"action": "save", "expected_revision": 1})
    assert errors("ReviewRequest", {"action": "reject", "expected_revision": 1})
    assert not errors("ReviewRequest", {"action": "approve", "expected_revision": 1})
    assert not errors(
        "ReviewRequest", {"action": "reject", "expected_revision": 1, "reason": "Mükerrer"}
    )


def test_auto_approve_stays_closed() -> None:
    assert SCHEMAS["ReviewPolicy"]["properties"]["auto_approve"]["const"] is False


def test_operations_declare_access_rules() -> None:
    scopes = set(SCHEMAS["ApiScope"]["enum"])
    roles = set(SCHEMAS["Role"]["enum"])
    used: set[str] = set()
    ids = []
    for path, method, op in operations():
        where = f"{method.upper()} {path}"
        ids.append(op["operationId"])
        assert op["x-sprint"] in range(5), where
        if op.get("security") == []:
            continue
        assert set(op["x-roles"]) <= roles, where
        assert op["x-roles"], where
        assert "401" in op["responses"], where
        session_only = op.get("security") == [{"SessionCookie": []}]
        assert (op["x-scope"] is None) is session_only, where
        if op["x-scope"] is not None:
            assert op["x-scope"] in scopes, where
            used.add(op["x-scope"])
        refs = {p.get("$ref", "") for p in op.get("parameters", [])}
        writes = method != "get"
        assert ("#/components/parameters/CsrfToken" in refs) is writes, where
        if "{" in path:
            assert "404" in op["responses"], where
    assert used == scopes
    assert len(ids) == len(set(ids))


@pytest.mark.skipif(
    not DATA_MODEL.exists(), reason="docs/ public CI kopyasında yok; yerelde make check denetler"
)
def test_data_model_document_uses_contract_enums() -> None:
    text = DATA_MODEL.read_text(encoding="utf-8")
    documented = {
        name: re.findall(r"`([^`]+)`", values)
        for name, values in re.findall(r"^\| `(\w+)` \| (.+?) \|$", text, flags=re.MULTILINE)
        if name in SCHEMAS
    }
    expected = {
        "Role",
        "ApiScope",
        "DocumentStatus",
        "JobStatus",
        "JobStage",
        "ValueType",
        "EvidenceSource",
        "MissingReason",
        "WebhookEventType",
    }
    assert set(documented) == expected
    for name, values in documented.items():
        assert values == SCHEMAS[name]["enum"], name


@pytest.mark.parametrize("name", ["ValueType", "EvidenceSource", "MissingReason", "ReasonCode"])
def test_python_types_match_contract(name: str) -> None:
    literals = get_args(getattr(types, name).__value__)
    assert list(literals) == SCHEMAS[name]["enum"]


@pytest.mark.parametrize(
    "path", ["schemas/invoice.v1.json", "examples/schema-definition.waybill.json"]
)
def test_python_schema_reads_definitions(path: str) -> None:
    definition = load(path)
    model = types.DocumentSchema.model_validate(definition)
    assert model.model_dump(exclude_unset=True) == definition
    assert types.DocumentSchema.model_fields.keys() == (
        SCHEMAS["DocumentSchemaDefinition"]["properties"].keys()
    )
    with pytest.raises(ValidationError):
        types.DocumentSchema.model_validate(definition | {"x": 1})
