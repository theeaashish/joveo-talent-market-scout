"""Synthetic B6 fixtures. No network, no generated expected values."""

import json
from datetime import UTC, datetime, timedelta
from typing import Literal
from unittest.mock import AsyncMock

from intake_cases import MARKETS, bootstrap, output
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import build_graph, start
from app.agent.schemas.intake import HiringRequest
from app.agent.schemas.search import Listing, SearchLimits
from app.providers.jobs.base import JobsPage

AS_OF = datetime(2026, 12, 12, 12, tzinfo=UTC)
ROLE = "Data Analyst"
CITY = "Austin"


def listing(
    i,
    days,
    company,
    skills,
    low,
    high,
    period: Literal["year", "week", "month", "hour"] = "year",
    **extra,
):
    """Construct a synthetic Listing fixture for market analysis tests."""
    return Listing(
        provider_id=str(i),
        url=None,
        title=ROLE,
        company=company,
        location=CITY,
        area=["US", "Texas", CITY],
        created=AS_OF - timedelta(days=days),
        snippet=f"Skills required for team {i}: {skills}",
        salary_min=str(low),
        salary_max=str(high),
        salary_currency="USD",
        salary_period=period,
        salary_is_predicted=i == 5 and company is None,
        full_time=True,
        **extra,
    )


FIVE = [
    listing(1, 1, "Atlas", "Postgres, PostgreSQL, SQL", 25, 25, "hour"),
    listing(2, 7, "ATLAS", "PostgreSQL", 50000, 70000),
    listing(3, 8, "Birch", "SQL, SQL", 80000, 80000),
    listing(4, 10, "Cedar", "Python", 100000, 100000),
    listing(5, 14, None, "NoSQL", 75000, 75000),
]
LARGE = [
    listing(
        i,
        i % 14,
        "Company " + str(i),
        "Postgres" if i % 2 else "Postgres, PostgreSQL, Python",
        50000 + 100 * i,
        50000 + 100 * i,
    )
    for i in range(201)
]


def observation(row):
    """Build a synthetic PostingExtraction dictionary from a packed ad payload."""
    text = row["spans"][0]["text"]

    return dict(
        evidence_id=row["id"],
        employer=row["employer"],
        recency=None,
        pay=None,
        period=None,
        currency=None,
        work_mode=None,
        skills=text.split(": ")[-1].split(", "),
    )


async def extract_ads(prompt, model):
    """Simulate batch LLM extraction by echoing literal skills from packed ads."""
    return {"rows": [observation(row) for row in json.loads(prompt[-1][1])["ads"]]}


class Jobs:
    """In-memory JobsProvider returning slices of synthetic Listing rows."""

    name = "fixture"

    def __init__(self, rows):
        """Store the synthetic listing rows to paginate across requests."""
        self.rows = rows

    async def page(self, selection, page, size, allowance):
        """Return one page slice of synthetic listings."""
        rows = self.rows[(page - 1) * size : page * size]

        return JobsPage(len(rows), rows)


async def run(rows, *, target=100, saver=None, **kwargs):
    """Execute the full research graph against synthetic rows and return final state."""
    initial = kwargs.pop("initial", None) or bootstrap(
        HiringRequest(request_text="Data Analyst, Austin, US", target=target)
    )
    scope = output(country="US", locality=CITY, location="Austin, US")
    call = dict(
        name="search_jobs", args=dict(query=ROLE, country="US", where=CITY, days=30), id="1"
    )
    graph = build_graph(
        AsyncMock(return_value=scope),
        markets=MARKETS,
        jobs=Jobs(rows),
        select=AsyncMock(return_value=AIMessage(content="", tool_calls=[call])),
        limits=SearchLimits(max_requests=26),
        checkpointer=saver or InMemorySaver(),
        analyse=kwargs.pop("analyse", extract_ads),
        **kwargs,
    )

    return (await start(graph, initial)).values
