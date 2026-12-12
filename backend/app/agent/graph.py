from collections.abc import Mapping

from langgraph.graph import END, START, StateGraph

from app.agent.nodes.intake import intake
from app.agent.routing import after_intake
from app.agent.state import AgentState, IntakeInput, Route
from app.providers.llm.gemini import Extractor


def build_graph(
    extract: Extractor, *, markets: Mapping[str, str | None], fallback_verified: bool = False
):
    """Supply confirmed country codes and their verified native currency, if known."""
    profiles = dict(markets)

    async def assess(state: IntakeInput):
        """Run the intake node with the configured extractor and market profiles."""
        return await intake(
            state, extract=extract, markets=profiles, fallback_verified=fallback_verified
        )

    def boundary(route: Route):
        """Create a terminal node function that records the chosen route."""

        def finish(state: AgentState):
            """Return the terminal route update for the graph state."""
            return {"route": route}

        return finish

    graph = StateGraph(AgentState, input_schema=IntakeInput)
    graph.add_node("intake", assess)
    graph.add_edge(START, "intake")

    for route in ("plan", "clarify", "stop"):
        graph.add_node(route, boundary(route))
        graph.add_edge(route, END)

    graph.add_conditional_edges("intake", after_intake)

    return graph.compile()
