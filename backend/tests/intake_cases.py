from uuid import uuid4

from app.agent.schemas.intake import HiringRequest, PreferenceSnapshot
from app.agent.state import IntakeInput

MARKETS = {"IN": "INR", "US": "USD"}
CLEAR = "Data Analyst, Bangalore, India"


def output(**changes):
    """Build a baseline valid extracted scope dictionary with optional overrides."""
    return (
        dict(
            role="Data Analyst",
            location="Bangalore, India",
            locality="Bangalore",
            geography="city",
            country="IN",
            seniority=None,
            work_mode=None,
            required_skills=None,
            currency=None,
            candidate_titles=[],
            incompatible=[],
            ambiguous_role=False,
            prose_conflicts=[],
        )
        | changes
    )


def bootstrap(request: HiringRequest, saved: str | None = None) -> IntakeInput:
    """Construct an initial IntakeInput state for running the intake graph."""
    return IntakeInput(
        run_id=str(uuid4()),
        schema_version=1,
        policy_version=1,
        request=request,
        defaults=PreferenceSnapshot(currency=saved),
    )
