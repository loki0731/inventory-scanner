"""Contract for equipment data supplied by full Inventory."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


Value = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00-\x1f]+$")]
Record = Annotated[dict[Value, Value], Field(min_length=1, max_length=24)]
Rows = Annotated[list[Record], Field(max_length=512)]
SECTIONS = {
    "hardware": "Hardware", "interfaces": "Interfaces", "transceivers": "Transceivers",
    "power_supplies": "Power supplies", "batteries": "Batteries",
}
PROFILE_FIELDS = ("device_type", "vendor", "model", "platform", "firmware", "serial_number")


class DeviceObservation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    device_type: Literal["switch", "router", "firewall", "access_point", "controller", "storage", "ups", "pdu", "other"]
    vendor: Value
    model: Value
    platform: Value
    firmware: Value | None = None
    serial_number: Value | None = None
    hardware: Rows = Field(default_factory=list)
    interfaces: Rows = Field(default_factory=list)
    transceivers: Rows = Field(default_factory=list)
    power_supplies: Rows = Field(default_factory=list)
    batteries: Rows = Field(default_factory=list)

    @model_validator(mode="after")
    def bound_table_width(self):
        for key in SECTIONS:
            if len({column for row in getattr(self, key) for column in row}) > 24:
                raise ValueError(f"{key} supports up to 24 different columns")
        return self

    def document(self):
        data = self.model_dump(mode="json", exclude_none=True)
        return {
            "profile": {key: data[key] for key in PROFILE_FIELDS if key in data},
            "sections": {key: data[key] for key in SECTIONS if data[key]},
        }
