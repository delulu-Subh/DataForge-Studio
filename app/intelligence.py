from typing import Protocol


class NarrativeProvider(Protocol):
    """Interface for optional, provider-independent report narration."""
    def explain(self, finding: dict) -> str: ...


class DeterministicNarrativeProvider:
    """No-network fallback: uses only already calculated finding evidence."""
    def explain(self, finding: dict) -> str:
        return str(finding.get("description", "No explanation is available for this finding."))


class EvidenceValidationError(ValueError):
    pass


def validate_findings(findings: list[dict]) -> list[dict]:
    """Validate the structure of findings before any narrative is generated."""
    validated = []
    seen = set()
    for index, finding in enumerate(findings):
        if not isinstance(finding, dict):
            raise EvidenceValidationError(f"Finding {index + 1} is not an object.")
        required = ("finding_id", "title", "description", "evidence", "sample_size", "source_analysis")
        missing = [key for key in required if key not in finding]
        if missing:
            raise EvidenceValidationError(f"Finding {index + 1} is missing: {', '.join(missing)}.")
        if not isinstance(finding["evidence"], dict):
            raise EvidenceValidationError(f"Finding {finding['finding_id']} must contain an evidence object.")
        if finding["finding_id"] in seen:
            raise EvidenceValidationError(f"Duplicate finding ID: {finding['finding_id']}.")
        seen.add(finding["finding_id"])
        try:
            sample_size = int(finding["sample_size"])
        except (TypeError, ValueError) as exc:
            raise EvidenceValidationError(f"Finding {finding['finding_id']} has an invalid sample size.") from exc
        if sample_size < 0:
            raise EvidenceValidationError(f"Finding {finding['finding_id']} has a negative sample size.")
        validated.append({**finding, "sample_size": sample_size})
    return validated


class NarrativeService:
    def __init__(self, provider: NarrativeProvider | None = None):
        self.provider = provider or DeterministicNarrativeProvider()

    def explain_findings(self, findings: list[dict]) -> list[dict]:
        explained = []
        for finding in validate_findings(findings):
            try:
                narrative = self.provider.explain(finding)
            except Exception:
                narrative = finding.get("description", "No explanation is available for this finding.")
            explained.append({**finding, "narrative": str(narrative or finding.get("description", ""))})
        return explained


# A hosted/local language-model adapter can implement NarrativeProvider later.
# The default deliberately makes no network calls and cannot alter calculated values.
