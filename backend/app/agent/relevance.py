"""Conservative phrase matching shared by planning and evidence collection."""

import re
import unicodedata
from datetime import timedelta

import pycountry

from app.agent.schemas.search import Listing, SearchPlan

ALIASES = {
    "sr": "senior",
    "jr": "junior",
    "engineers": "engineer",
    "developers": "developer",
    "analysts": "analyst",
    "managers": "manager",
    "scientists": "scientist",
    "bangalore": "bengaluru",
    "postgres": "postgresql",
    "js": "javascript",
}
LEVELS = {"senior", "junior", "lead", "principal", "staff", "intern", "entry level", "mid level"}
MODES = {
    "remote": ("remote", "remotely", "work from home", "wfh"),
    "hybrid": ("hybrid",),
    "on_site": ("on site", "onsite", "in office"),
}


TOKEN = re.compile(r"\b(?:back|front)[ -]+end\b|\bfull[ -]+stack\b|\.net\b|\w+(?:\+\+|#)?", re.I)


def normalized_token(match: re.Match[str]) -> str:
    """Lowercase, strip internal hyphens/spaces, and apply canonical token aliases."""
    word = re.sub(r"[ -]", "", match.group().casefold())

    return ALIASES.get(word, word)


def key(value: str | None) -> str:
    """Normalize a string into space-joined canonical tokens."""
    text = unicodedata.normalize("NFKC", value or "")

    return " ".join(normalized_token(token) for token in TOKEN.finditer(text))


JOB_WORDS = r"(?:jobs?|roles?|positions?|openings?|vacancies|vacancy|opportunities|postings?)"
ENGINEERING = (
    r"(?:software|back[ -]?end|front[ -]?end|full[ -]?stack|web|mobile|data|AI|ML|machine learning|"
    r"civil|mechanical|electrical|platform|cloud|DevOps|security|QA)"
)


def canonical_role(value: str) -> str:
    """Clean grounded title phrases without dropping discipline or level qualifiers."""
    title = value.strip().rstrip("?!.,").strip()
    title = re.sub(rf"^{JOB_WORDS} (?:as|for) (?:an? )?", "", title, flags=re.I)
    title = re.sub(rf"\s+(?:job )?{JOB_WORDS}$", "", title, flags=re.I)
    return re.sub(rf"\b({ENGINEERING}) engineering$", r"\1 Engineer", title, flags=re.I)


def alternate_title(role: str) -> str | None:
    """Supply a reviewed equivalent when the extractor omits it."""
    phrase = key(role)
    if re.search(
        r"\b(software|backend|frontend|fullstack|web|mobile) (engineer|developer)$", phrase
    ):
        sibling = "Developer" if phrase.endswith("engineer") else "Engineer"
        return re.sub(r"\b(?:engineers?|developers?)$", sibling, role, flags=re.I)
    return {
        "ai engineer": "Artificial Intelligence Engineer",
        "artificial intelligence engineer": "AI Engineer",
        "ml engineer": "Machine Learning Engineer",
        "machine learning engineer": "ML Engineer",
    }.get(phrase)


def equivalent_titles(role: str, candidates: list[str]) -> list[str]:
    """Require the same discipline and a reviewed equivalent occupational phrase."""

    def family(title: str) -> str:
        """Normalize occupational synonyms into a comparable discipline family key."""
        phrase = key(title)
        phrase = re.sub(
            r"\b(software|backend|frontend|fullstack|web|mobile) developer$", r"\1 engineer", phrase
        )

        return re.sub(r"\b(?:analytics|analysis) specialist$", "analyst", phrase)

    seen = {key(role)}
    variants = []

    for candidate in candidates:
        title = canonical_role(candidate)
        normalized = key(title)
        if normalized and normalized not in seen and family(title) == family(role):
            variants.append(title.strip())
            seen.add(normalized)

    alternative = alternate_title(role)
    if alternative and len(alternative) <= 120 and key(alternative) not in seen:
        variants.append(alternative)
    return variants[:2]


def contains(text: str, phrase: str) -> bool:
    """Return True if the normalized phrase appears as whole space-delimited tokens in text."""
    return bool(phrase) and f" {phrase} " in f" {text} "


def positive_match(text: str, phrase: str) -> re.Match[str] | None:
    """Match whole tokens and reject local negation, including 'SQL not required'."""
    if not phrase:
        return None

    for match in re.finditer(r"(?<!\S)" + re.escape(phrase) + r"(?!\S)", text):
        left = text[: match.start()].split()[-4:]
        right = text[match.end() :].split()[:4]

        if set(left) & {"no", "not", "without", "never", "non", "excluding"}:
            continue

        if re.match(
            r"(?:(?:is|experience|skills|are) )*(?:not|optional|unnecessary)\b", " ".join(right)
        ):
            continue

        return match

    return None


def matches_location(row: Listing, plan: SearchPlan) -> bool:
    """Verify a listing's area hierarchy or display location matches the planned market."""
    country = pycountry.countries.get(alpha_2=plan.country)
    if not country:
        return False

    names = {key(country.name), key(country.alpha_2), key(country.alpha_3)}
    if plan.country == "GB":
        names.add("uk")

    if plan.country == "US":
        names.add("united states of america")

    area = [key(value) for value in row.area]
    display = [key(part) for part in (row.location or "").split(",")]

    if area:
        if area[0] not in names:
            return False
        places = area[1:]
    elif display[-1] in names:
        places = display[:-1]
    else:
        return False

    if plan.geography == "country":
        return True

    if plan.geography == "statewide":
        return bool(places) and places[0 if area else -1] == key(plan.location)

    if plan.region and key(plan.region) not in places:
        return False

    locality = key(plan.location)
    if not area:
        return bool(places) and places[0] == locality

    # A region name alone cannot prove a match to a city of the same name.
    if len(places) >= 2:
        return locality in places[1:]

    return display[0] == locality or places == [locality]


def evaluate(row: Listing, plan: SearchPlan, days: int) -> tuple[list[str], dict[str, str]]:
    """Check a listing against all search plan constraints and return exclusions and skill spans."""
    reasons = []
    title = key(row.title)
    source = f"{row.title} {row.snippet}"
    tokens = list(TOKEN.finditer(source))
    text = " ".join(normalized_token(token) for token in tokens)

    if not any(contains(title, key(role)) for role in [plan.role, *plan.variants]):
        reasons.append("role")

    if not matches_location(row, plan):
        reasons.append("location")

    if plan.seniority:
        level = key(plan.seniority)
        if not positive_match(text, level) or any(
            contains(title, other) and not contains(level, other) for other in LEVELS
        ):
            reasons.append("seniority")

    if plan.work_mode != "any":
        cues = {
            mode
            for mode, terms in MODES.items()
            if any(positive_match(text, term) for term in terms)
        }
        if cues != {plan.work_mode}:
            reasons.append("work_mode")

    spans = {}

    for skill in [*plan.required_skills, *plan.preferred_skills]:
        match = positive_match(text, key(skill))
        if match:
            # Each normalized token maps back to a span in the cleaned provider text.
            start = text.count(" ", 0, match.start())
            end = start + match.group().count(" ")
            spans[skill] = source[tokens[start].start() : tokens[end].end()]
        elif skill in plan.required_skills:
            reasons.append(f"skill:{skill}")

    if row.created is None:
        reasons.append("unknown_date")
    elif row.created > plan.as_of:
        reasons.append("future")
    elif row.created < plan.as_of - timedelta(days=days):
        reasons.append("too_old")

    return reasons, spans
