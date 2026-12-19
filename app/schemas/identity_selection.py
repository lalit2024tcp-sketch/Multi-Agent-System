"""Request/response models for simulated identity selection."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.identity import EmployeeIdentity


class SimulatedIdentitySelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    employee_id: str = Field(pattern=r"^EMP-\d{4}$")


class SimulatedIdentityResponse(BaseModel):
    simulated: bool = True
    identity: EmployeeIdentity
