"""Validated contracts shared by deterministic and AI reviewers."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Finding(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    severity: Literal["CRITICAL", "WARNING", "INFO"]
    file: str = Field(min_length=1, max_length=4096)
    message: str = Field(min_length=1, max_length=2000)
    line: int | None = Field(default=None, ge=1)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    has_critical_issues: bool
    summary: str = Field(min_length=1, max_length=2000)
    findings: list[Finding] = Field(max_length=2000)

    @model_validator(mode="after")
    def consistent_severity(self):
        critical = any(item.severity == "CRITICAL" for item in self.findings)
        if self.has_critical_issues != critical:
            raise ValueError("has_critical_issues must match the findings")
        return self
