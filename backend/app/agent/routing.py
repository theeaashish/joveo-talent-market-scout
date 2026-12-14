import structlog

from app.agent.state import AgentState, IntakeRoute

logger = structlog.get_logger(__name__)


def after_intake(state: AgentState) -> IntakeRoute:
    """Route to stop, clarify, or plan based on intake problem and issues."""
    if state.get("problem") or not state.get("scope"):
        route: IntakeRoute = "stop"
    elif state.get("issues"):
        route = "clarify"
    else:
        route = "plan"

    logger.debug(
        "Evaluated conditional route after intake",
        target_node=route,
        issue_count=len(state.get("issues", [])),
        has_problem=bool(state.get("problem")),
    )
    return route
