"""Adzuna listings only. Dates and all hard constraints are checked locally."""

import html
import json
import logging
import re
import unicodedata
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from time import perf_counter

import httpx
import structlog
from pydantic import SecretStr

from app.agent.schemas.search import Listing, ToolSelection
from app.providers.jobs.base import JobsError, JobsPage

BODY_LIMIT = 2 * 1024 * 1024
LINK = re.compile(r"https://(?:www\.)?adzuna\.(?:com|co\.uk|in|co\.in)/jobs/land/ad/\d{1,32}")
# Adzuna normalizes salary_min/salary_max to annual local-currency values per country endpoint.
MARKET_CURRENCIES = {"IN": "INR", "US": "USD"}
logger = structlog.get_logger(__name__)


def _safe_log(record: logging.LogRecord) -> bool:
    """Suppress httpx log records containing Adzuna URLs and query credentials."""
    # HTTPX logs the full URL at INFO even with application debug logging off.
    return "api.adzuna.com" not in record.getMessage()


for _client_logger_name in ("httpx", "httpx2"):
    _client_logger = logging.getLogger(_client_logger_name)
    if _safe_log not in _client_logger.filters:
        _client_logger.addFilter(_safe_log)


def clean(value: object, limit: int = 200) -> str:
    """Normalize, strip HTML/controls/contacts, and truncate a provider text field."""
    if not isinstance(value, str):
        return ""

    value = unicodedata.normalize("NFKC", html.unescape(value[: limit * 4]))
    value = re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff]", " ", value)
    value = re.sub(r"<[^<>]*>", " ", value)
    value = re.sub(r"(?i)https?://\S+|(?<!\S)\S+@\S+|(?:\+?\d[ .()-]*){8,}", " ", value)

    return " ".join(value.split())[:limit].strip()


def timestamp(value: object) -> datetime | None:
    """Parse an ISO-8601 timestamp string with timezone info into UTC."""
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo:
                return parsed.astimezone(UTC)
        except (ValueError, OverflowError):
            pass

    return None


def amount(value: object) -> str | None:
    """Validate and format a positive finite salary amount as a plain decimal string."""
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 < number <= 10**15 and int(number.as_tuple().exponent) >= -6:
            return format(number.normalize(), "f")
    except (InvalidOperation, ValueError):
        pass

    return None


def parse_listing(row: object, *, country: str | None = None) -> Listing | None:
    """Map a raw Adzuna JSON result dictionary into a sanitized Listing, or None."""
    if not isinstance(row, dict):
        return None

    title = clean(row.get("title"))
    if not title:
        return None

    company = row.get("company")
    location = row.get("location")
    area = location.get("area") if isinstance(location, dict) else None
    raw_id = row.get("id")
    identifier = str(raw_id) if type(raw_id) in (int, str) else ""
    url = str(row.get("redirect_url", "")).split("?")[0]
    predicted = {"true": True, "1": True, "false": False, "0": False}
    salary_min = amount(row.get("salary_min"))
    salary_max = amount(row.get("salary_max"))
    currency = MARKET_CURRENCIES.get(country.upper()) if country else None
    has_unit = bool((salary_min or salary_max) and currency)

    return Listing(
        provider_id=identifier if re.fullmatch(r"[\w.-]{1,128}", identifier) else None,
        url=url if LINK.fullmatch(url) else None,
        title=title,
        company=clean(company.get("display_name")) or None if isinstance(company, dict) else None,
        location=clean(location.get("display_name")) or None
        if isinstance(location, dict)
        else None,
        area=[clean(item, 120) for item in area[:12]] if isinstance(area, list) else [],
        created=timestamp(row.get("created")),
        snippet=clean(row.get("description"), 8192),
        snippet_incomplete=True,
        source_cut=isinstance(row.get("description"), str) and len(row["description"]) > 8192,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_currency=currency if has_unit else None,
        salary_period="year" if has_unit else None,
        salary_is_predicted=predicted.get(str(row.get("salary_is_predicted")).lower()),
    )


def retry_after(value: str | None) -> float | None:
    """Parse an HTTP Retry-After header (seconds or HTTP-date) into a delay in seconds."""
    if value:
        try:
            if value.isdigit():
                return float(value)

            return max(0, (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass

    return None


def check_response(response: httpx.Response) -> None:
    """Raise a safe JobsError when an Adzuna HTTP response is non-200 or invalid."""
    code = response.status_code

    if code == 429 or code >= 500:
        raise JobsError(
            "rate_limit" if code == 429 else "server",
            transient=True,
            retry_after=retry_after(response.headers.get("retry-after")),
        )

    if code in (401, 403):
        raise JobsError("credentials")

    if code == 400:
        raise JobsError("query")

    if code != 200 or response.headers.get("content-encoding", "identity") != "identity":
        raise JobsError("contract")


class Adzuna:
    """Adzuna Jobs API client implementing the JobsProvider protocol."""

    name = "adzuna"

    def __init__(self, client: httpx.AsyncClient, app_id: SecretStr, app_key: SecretStr):
        """Initialize the Adzuna client with an HTTP client and API credentials."""
        self.client = client
        self.app_id = app_id
        self.app_key = app_key

    async def page(
        self, selection: ToolSelection, page: int, size: int, allowance: int
    ) -> JobsPage:
        """Fetch one page of Adzuna listings and map up to allowance rows."""
        if not re.fullmatch("[A-Z]{2}", selection.country) or page < 1:
            raise JobsError("query")

        url = f"https://api.adzuna.com/v1/api/jobs/{selection.country.lower()}/search/{page}"
        params = {
            "app_id": self.app_id.get_secret_value(),
            "app_key": self.app_key.get_secret_value(),
            "what": selection.query,
            "results_per_page": str(size),
        }

        if selection.where:
            params["where"] = selection.where

        body = bytearray()
        started_at = perf_counter()
        logger.debug(
            "Adzuna page request started",
            country=selection.country,
            page=page,
            size=size,
            allowance=allowance,
            has_where=bool(selection.where),
        )

        try:
            async with self.client.stream(
                "GET",
                url,
                params=params,
                follow_redirects=False,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                timeout=httpx.Timeout(10, connect=3),
            ) as response:
                check_response(response)

                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > BODY_LIMIT:
                        raise JobsError("oversized")
                    body.extend(chunk)

            payload = json.loads(body, parse_float=Decimal)
        except JobsError as exc:
            duration_ms = round((perf_counter() - started_at) * 1000, 2)
            if exc.transient:
                logger.warning(
                    "Adzuna page request failed transiently",
                    country=selection.country,
                    page=page,
                    error_code=exc.code,
                    retry_after=exc.retry_after,
                    duration_ms=duration_ms,
                )
            else:
                logger.error(
                    "Adzuna page request failed",
                    country=selection.country,
                    page=page,
                    error_code=exc.code,
                    duration_ms=duration_ms,
                )
            raise
        except httpx.TimeoutException:
            logger.warning(
                "Adzuna page request timed out",
                country=selection.country,
                page=page,
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )
            raise JobsError("timeout", transient=True) from None
        except httpx.TransportError:
            logger.warning(
                "Adzuna page request transport error",
                country=selection.country,
                page=page,
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )
            raise JobsError("network", transient=True) from None
        except (ValueError, RecursionError, InvalidOperation, httpx.HTTPError):
            logger.error(
                "Adzuna page response contract error",
                country=selection.country,
                page=page,
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )
            raise JobsError("contract") from None

        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            logger.error(
                "Adzuna page response missing results list",
                country=selection.country,
                page=page,
                duration_ms=round((perf_counter() - started_at) * 1000, 2),
            )
            raise JobsError("contract")

        rows = payload["results"]
        parsed = [parse_listing(row, country=selection.country) for row in rows[:allowance]]
        logger.info(
            "Adzuna page request succeeded",
            country=selection.country,
            page=page,
            raw_count=len(rows),
            parsed_count=len(parsed),
            duration_ms=round((perf_counter() - started_at) * 1000, 2),
            success=True,
        )

        return JobsPage(
            raw=len(rows),
            rows=parsed,
        )
