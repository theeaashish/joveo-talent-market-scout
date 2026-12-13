from app.agent.state import AgentState, IntakeRoute


def after_intake(state: AgentState) -> IntakeRoute:
    """Route to stop, clarify, or plan based on intake problem and issues."""
    if state.get("problem") or not state.get("scope"):
        return "stop"
    return "clarify" if state.get("issues") else "plan"
