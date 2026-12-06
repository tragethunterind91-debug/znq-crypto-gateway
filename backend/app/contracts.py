from pydantic import BaseModel, ConfigDict, Field


class AdminSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dev_token: str = Field(min_length=32, max_length=256)


class AdminSessionResponse(BaseModel):
    authenticated: bool
    role: str
    environment: str


class HealthResponse(BaseModel):
    status: str
    mode: str
