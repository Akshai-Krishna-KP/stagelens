"""Validated contracts shared by deterministic and AI reviewers."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Finding(StrictModel):
    severity: Literal["CRITICAL", "WARNING", "INFO"]
    file: str = Field(min_length=1, max_length=4096)
    message: str = Field(min_length=1, max_length=2000)
    line: int | None = Field(default=None, ge=1)


class Review(StrictModel):
    has_critical_issues: bool
    summary: str = Field(min_length=1, max_length=2000)
    findings: list[Finding] = Field(max_length=2000)

    @classmethod
    def from_findings(cls, summary: str, findings: list[Finding]) -> "Review":
        return cls(has_critical_issues=cls.has_critical(findings), summary=summary, findings=findings)

    @staticmethod
    def has_critical(findings: list[Finding]) -> bool:
        return any(item.severity == "CRITICAL" for item in findings)

    @model_validator(mode="after")
    def consistent_severity(self):
        if self.has_critical_issues != self.has_critical(self.findings):
            raise ValueError("has_critical_issues must match the findings")
        return self
