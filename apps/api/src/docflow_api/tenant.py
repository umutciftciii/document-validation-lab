"""Çalışma alanı ayarları: `/v1/tenant/settings`."""

from typing import Annotated

from docflow_contracts.tax_ids import is_valid
from fastapi import APIRouter, Depends
from psycopg.rows import class_row
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from docflow_api.access import EVERYONE, MANAGERS, Access, Principal
from docflow_api.flows import RetentionDays

router = APIRouter(prefix="/v1/tenant/settings")
Reader = Annotated[Principal, Depends(Access(None, EVERYONE))]
Manager = Annotated[Principal, Depends(Access(None, MANAGERS))]
type TaxId = Annotated[str, StringConstraints(pattern=r"^[0-9A-Z]{5,20}$")]


class TenantSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tax_ids: list[TaxId] = Field(max_length=20)
    retention_days: RetentionDays

    @field_validator("tax_ids")
    @classmethod
    def usable(cls, value: list[str]) -> list[str]:
        """Yanlış yazılmış numara hiçbir belgeyle eşleşmez ve denetimi sessizce kapatır."""
        if len(set(value)) != len(value):
            raise ValueError("numara tekrarı")
        if any(is_valid(number) is False for number in value):
            raise ValueError("geçersiz VKN veya TCKN")
        return value


@router.get("")
def get_settings(principal: Reader) -> TenantSettings:
    with principal.transaction() as connection:
        found = (
            connection.cursor(row_factory=class_row(TenantSettings))
            .execute(
                "SELECT tax_ids, retention_default_days AS retention_days"
                " FROM tenant WHERE id = %s",
                [principal.tenant_id],
            )
            .fetchone()
        )
    assert found is not None  # noqa: S101
    return found


@router.put("")
def update_settings(body: TenantSettings, principal: Manager) -> TenantSettings:
    with principal.transaction() as connection:
        changed = connection.execute(
            "UPDATE tenant SET tax_ids = %(ids)s, retention_default_days = %(days)s"
            " WHERE id = %(id)s"
            " AND (tax_ids, retention_default_days) <> (%(ids)s::text[], %(days)s::integer)",
            {"ids": body.tax_ids, "days": body.retention_days, "id": principal.tenant_id},
        )
        if changed.rowcount:
            # Şahıs firmasında numara TCKN olabilir: kayda yalnızca adet yazılır.
            metadata = {"tax_ids": len(body.tax_ids), "retention_days": body.retention_days}
            principal.audit(
                connection, "tenant.settings_updated", "tenant", principal.tenant_id, metadata
            )
    return body
