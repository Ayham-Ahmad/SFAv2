from pydantic import BaseModel, ConfigDict


class VerifierResult(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra=lambda schema: schema.update({
            "required": list(schema.get("properties", {}).keys())
        }),
    )

    verified: bool
    issues: list[str]
    corrected_answer: str = ""
