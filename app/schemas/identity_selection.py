"""Request/response models for simulated identity selection."""

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.identity import EmployeeIdentity


class SimulatedIdentitySelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    employee_id: str = Field(pattern=r"^EMP-\d{4}$")


class SimulatedIdentityResponse(BaseModel):
    simulated: bool = True
    identity: EmployeeIdentity


class SimulatedIdentityList(BaseModel):
    simulated: bool = True
    identities: list[EmployeeIdentity]


class SessionSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    employee_id: str = Field(pattern=r"^EMP-\d{4}$")


class SessionResponse(BaseModel):
    simulated: bool = True
    session_id: str
    employee_id: str
    valid: bool = True
