"""Bind the research graph to its production providers for the application lifespan."""

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx

from app.agent.graph import ResearchGraph, open_graph
from app.core.config import Settings
from app.providers.jobs.adzuna import Adzuna
from app.providers.llm.gemini import (
    gemini_analysis,
    gemini_composer,
    gemini_extractor,
    gemini_selector,
)


@asynccontextmanager
async def production_graph(settings: Settings) -> AsyncGenerator[ResearchGraph, None]:
    """Build and yield the production ResearchGraph wired with live Gemini and Adzuna clients."""
    if not {"HISTORY_TTL_HOURS", "PAUSE_TTL_HOURS"} <= settings.model_fields_set:
        raise RuntimeError(
            "Set HISTORY_TTL_HOURS and PAUSE_TTL_HOURS within verified usage rights."
        )

    key = settings.GEMINI_API_KEY

    if not (key and settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY and settings.API_TOKENS):
        raise RuntimeError("Configure private API_TOKENS and Gemini and Adzuna credentials.")

    async with AsyncExitStack() as stack:
        client = await stack.enter_async_context(httpx.AsyncClient(trust_env=False))
        jobs = Adzuna(client, settings.ADZUNA_APP_ID, settings.ADZUNA_APP_KEY)

        async with open_graph(
            settings,
            gemini_extractor(key, stack),
            markets={"IN": "INR", "US": "USD"},
            jobs=jobs,
            select=gemini_selector(key, stack),
            analyse=gemini_analysis(key, stack),
            compose=gemini_composer(key, stack),
        ) as graph:
            yield graph
