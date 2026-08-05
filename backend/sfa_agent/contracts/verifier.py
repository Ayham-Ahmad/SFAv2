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


class VerifierVerdict(BaseModel):
    """Lean output of the LLM verification pass.

    The verifier only judges the proposed answer; it does NOT write a
    corrected answer. ``corrected_answer`` is never consumed downstream, so
    requiring it from the model just added output tokens and a retry surface
    for a field nobody uses. The full ``VerifierResult`` (with the empty
    corrected_answer) is reconstructed by ``run_verifier``.
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra=lambda schema: schema.update({
            "required": list(schema.get("properties", {}).keys())
        }),
    )

    verified: bool
    issues: list[str]


class AdjudicationResult(BaseModel):
    """Verdict of the strict verification-adjudication agent.

    ``unsupported`` holds only the automatically-flagged claims the agent
    could NOT trace back to the retrieved data (years inside date strings,
    quoted SQL literals, derived row counts, and rounded/scaled figures are
    expected to be dismissed). An empty list means every flagged number is
    supported by the data.
    """

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra=lambda schema: schema.update({
            "required": list(schema.get("properties", {}).keys())
        }),
    )

    unsupported: list[str]
