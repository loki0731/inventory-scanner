"""Evaluate declarative checks against an existing inventory document."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


CheckText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class HostFieldCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["host_field"]
    field: Literal["hostname", "platform", "os_name", "os_version", "architecture"]
    equals: CheckText


class ApplicationCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["application"]
    name: CheckText
    present: bool = True


class InventoryCheckDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: list[Annotated[HostFieldCheck | ApplicationCheck, Field(discriminator="kind")]] = Field(min_length=1, max_length=25)


def evaluate_inventory_checks(definition: InventoryCheckDefinition, payload: dict, software: list[dict]) -> list[dict]:
    identity = payload.get("asset") or {}
    os = identity.get("os") or {}
    fields = {
        "hostname": identity.get("hostname"),
        "platform": os.get("type"),
        "os_name": os.get("name"),
        "os_version": os.get("version"),
        "architecture": os.get("architecture"),
    }
    results = []
    for check in definition.checks:
        if isinstance(check, HostFieldCheck):
            value = fields[check.field]
            status = "UNKNOWN" if value is None else "PASS" if str(value).casefold() == check.equals.casefold() else "FAIL"
            results.append({**check.model_dump(), "observed": value, "status": status})
            continue
        matches = [item for item in software if item.get("name", "").casefold() == check.name.casefold()]
        if any(item.get("observation_status") != "STALE" for item in matches):
            observed = True
        elif matches or not payload.get("complete"):
            observed = None
        else:
            observed = False
        status = "UNKNOWN" if observed is None else "PASS" if observed == check.present else "FAIL"
        results.append({**check.model_dump(), "observed": observed, "status": status})
    return results
