from uuid import NAMESPACE_URL, uuid5

import structlog
from langgraph.types import interrupt

from app.agent.schemas.clarification import Clarification
from app.agent.state import AgentState

logger = structlog.get_logger(__name__)


def pending_question_set(state: AgentState) -> Clarification:
    """Build the deterministic Clarification payload for the current pause round."""
    ordinal = len(state.get("exchanges", [])) + 1
    token = uuid5(NAMESPACE_URL, f"{state['run_id']}:clarification:{ordinal}")

    return Clarification(
        pause_id=str(token),
        questions=state.get("questions", []),
        expires_at=state.get("expires_at"),
    )


def clarify(state: AgentState) -> dict[str, object]:
    """Pause the graph for user clarification and append the validated exchange on resume."""
    # LangGraph restarts this node on resume. Keep everything before interrupt pure.
    pause = pending_question_set(state)
    response = interrupt(pause.model_dump(mode="json"))
    exchange = pause.validate_response(response)
    logger.info(
        "Clarification interrupt resumed",
        pause_id=pause.pause_id,
        turn=len(state.get("exchanges", [])) + 1,
        answer_count=len(exchange.answers),
    )

    return {
        "exchanges": [*state.get("exchanges", []), exchange],
        "questions": [],
        "expires_at": None,
    }
