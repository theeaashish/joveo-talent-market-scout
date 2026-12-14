import re
from typing import Annotated, Literal, Self

import pycountry
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    ValidationError,
    ValidatorFunctionWrapHandler,
    field_validator,
    model_serializer,
    model_validator,
)


def public_text(value: str) -> str:
    """Ensure text is non-blank and free of control chars, emails, URLs, or phone numbers."""
    if not value.strip() or re.search(r"[\x00-\x1f\x7f-\x9f@]|https?://|(?:\d[ .()+-]*){8}", value):
        raise ValueError("Use nonblank public hiring criteria without contacts or controls")
    return value


def iso_currency(value: str) -> str:
    """Validate that a string is a recognized uppercase 3-letter ISO 4217 currency code."""
    if not re.fullmatch("[A-Z]{3}", value) or not pycountry.currencies.get(alpha_3=value):
        raise ValueError("Expected an uppercase ISO currency")
    return value


Text = Annotated[str, AfterValidator(public_text)]
Name = Annotated[Text, Field(max_length=120)]
Level = Annotated[Text, Field(max_length=40)]
Skills = Annotated[list[Annotated[Text, Field(max_length=60)]], Field(max_length=8)]
Currency = Annotated[str, AfterValidator(iso_currency)]
Geography = Literal["city", "region", "statewide", "country", "ambiguous", "missing"]
Mode = Literal["any", "remote", "hybrid", "on_site"]
ScopeField = Literal["role", "location", "seniority", "work_mode", "required_skills", "currency"]
Source = Literal["clarification", "structured", "prose", "memory", "native", "default"]


class Contract(BaseModel):
    """Strict, immutable base schema for all intake contracts."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class HiringRequest(Contract):
    """Inbound hiring scope request combining free-text and optional structured fields."""

    request_text: Annotated[Text, Field(max_length=2000)] | None = None
    role: Name | None = None
    location: Name | None = None
    seniority: Level | None = None
    work_mode: Mode | None = None
    required_skills: Skills | None = None
    currency: Currency | None = None
    target: int = Field(default=100, ge=1, le=300)
    review_plan: bool = False

    @model_serializer(mode="wrap")
    def serialize_supplied(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        """Serialize only explicitly supplied fields so omitted fields stay unset on replay."""
        # LangGraph checkpoints model_dump(). Omitted fields must stay absent on replay.
        return {k: v for k, v in handler(self).items() if k in self.model_fields_set}

    @model_validator(mode="after")
    def check_presence(self) -> Self:
        """Reject explicit null fields and require at least one core request identifier."""
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("Omit absent fields instead of sending null")

        if not (self.request_text or self.role or self.location):
            raise ValueError("Provide request_text, role or location")

        return self


class PreferenceSnapshot(Contract):
    """Saved user preference defaults applied when request fields are omitted."""

    currency: Currency | None = None


class Suggestions(Contract):
    """Model-proposed candidate options for an unresolved scope field."""

    field: ScopeField
    options: list[Name] = Field(max_length=4)


class ExtractedScope(Contract):
    """Structured hiring scope and conflict signals produced by the LLM extractor."""

    # Required nullable fields distinguish missing intent from incomplete generation.
    role: Name | None
    location: Name | None
    seniority: Level | None
    work_mode: Mode | None
    required_skills: Skills | None
    currency: Currency | None
    preferred_skills: Skills = Field(default_factory=list)
    prose_conflicts: list[ScopeField]
    country: str | None
    locality: Name | None
    geography: Geography
    ambiguous_role: bool
    incompatible: list[ScopeField]
    candidate_titles: list[Name] = Field(max_length=2)
    suggestions: list[Suggestions] = Field(default_factory=list, max_length=6)

    @field_validator("suggestions", mode="wrap")
    @classmethod
    def optional_suggestions(
        cls, value: object, handler: ValidatorFunctionWrapHandler
    ) -> list[Suggestions]:
        """Ignore malformed suggestion items instead of failing the full scope validation."""
        # Bad examples alone should never spend a correction call.
        try:
            return handler(value)
        except ValidationError:
            return []

    @model_validator(mode="after")
    def check_market(self) -> Self:
        """Validate ISO country codes and ensure locality matches the reported geography."""
        if self.country is not None and (
            not re.fullmatch("[A-Z]{2}", self.country)
            or not pycountry.countries.get(alpha_2=self.country)
        ):
            raise ValueError("Invalid ISO country")

        if self.geography in ("city", "region", "statewide") and not self.locality:
            if self.location:
                object.__setattr__(self, "locality", self.location.strip())
            else:
                raise ValueError("Missing locality")

        if self.geography in ("missing", "country") and self.locality:
            raise ValueError("Unexpected locality")

        return self


class Issue(Contract):
    """Validation or ambiguity issue detected for a single scope field."""

    field: ScopeField
    reason: Literal["missing", "ambiguous", "conflict", "region"]


class Question(Contract):
    """Clarification question generated for an unresolved scope issue."""

    id: str
    field: ScopeField
    text: str
    options: list[str]


class Exchange(Contract):
    """Completed clarification round pairing asked questions with validated answers."""

    pause_id: str
    questions: list[Question]
    answers: dict[str, str]


class CurrencyDecision(Contract):
    """Resolved currency selection, provenance, and native-market mismatch status."""

    requested: Currency | None
    native: Currency | None
    selected: Currency | None
    origin: Source | None
    mismatch: bool


class ScopeDraft(Contract):
    """Normalized hiring scope with field provenance and structured-vs-prose overrides."""

    role: Name | None
    candidate_titles: list[Name]
    location: Name | None
    country: str | None
    geography: Geography
    region: Name | None = None
    seniority: Level | None
    work_mode: Mode
    required_skills: Skills
    preferred_skills: Skills = Field(default_factory=list)
    currency_decision: CurrencyDecision
    provenance: dict[ScopeField, Source]
    overrides: dict[ScopeField, str | list[str] | None]


class RunProblem(Contract):
    """Terminal error descriptor explaining why intake could not proceed."""

    code: Literal[
        "UNSUPPORTED_MARKET",
        "MODEL_UNAVAILABLE",
        "NEEDS_REVISION",
        "BUDGET_EXHAUSTED",
        "INVALID_TOOL_CALL",
        "SOURCE_UNAVAILABLE",
        "SEARCH_STALLED",
        "INVALID_RESULT",
        "ANALYSIS_FAILED",
    ]
    message: str
    recovery: str
