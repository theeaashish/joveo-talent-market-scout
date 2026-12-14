from collections.abc import Mapping

from app.agent.schemas.intake import Exchange, Issue, Question, ScopeDraft, ScopeField, Suggestions

MAX_ROUNDS = 2
MAX_QUESTIONS = 3
WORK_MODES = {"Remote": "remote", "Hybrid": "hybrid", "On-site": "on_site", "Any": "any"}

QUESTIONS: dict[ScopeField, str] = {
    "role": "Which single role or discipline are you hiring for?",
    "location": "Which single city and country or wider market should I use?",
    "seniority": "Which seniority level should I use?",
    "work_mode": "Which work mode should I use?",
    "required_skills": "Which skills are mandatory, if any?",
    "currency": "Which currency should I use?",
}


def is_vague(field: ScopeField, answer: str) -> bool:
    """Return True when a clarification answer is non-committal or lacks specific intent."""
    value = answer.casefold().strip(" .!?")

    if value == "any":
        return field != "work_mode"

    return value in {
        "",
        "other",
        "anything",
        "whatever",
        "idk",
        "i don't know",
        "not sure",
        "unsure",
        "you decide",
        "no idea",
        "doesn't matter",
    }


def options_for(
    issue: Issue, scope: ScopeDraft, suggestions: list[str], markets: Mapping[str, str | None]
) -> list[str]:
    """Return up to four deduplicated answer choices plus Other for an unresolved issue."""
    field = issue.field
    choices = [value.strip() for value in suggestions if not is_vague(field, value)]

    if field == "work_mode":
        choices = list(WORK_MODES)
    elif issue.reason == "region":
        choices = [f"All of {scope.location}", *choices]
    elif not choices:
        if field == "role":
            if scope.role and scope.role.casefold() in {"engineer", "engineers"}:
                choices = ["Civil engineer", "Software engineer", "Mechanical engineer"]
            else:
                choices = ["Data analyst", "Software engineer", "Product manager"]
        elif field == "location":
            choices = list(markets)
        elif field == "currency":
            choices = [code for code in markets.values() if code] or ["USD", "EUR", "INR"]
        elif field == "seniority":
            choices = ["Junior", "Mid-level", "Senior"]
        elif field == "required_skills":
            choices = ["No mandatory skills"]

    distinct: dict[str, str] = {}
    for choice in choices:
        distinct.setdefault(choice.casefold(), choice)

    return [*list(distinct.values())[:4], "Other"]


def questions_for(
    issues: list[Issue],
    scope: ScopeDraft,
    suggestions: list[Suggestions],
    markets: Mapping[str, str | None],
    exchanges: list[Exchange],
) -> list[Question]:
    """Build up to two clarification questions within round and question budget limits."""
    asked = [q.field for exchange in exchanges for q in exchange.questions]
    remaining = MAX_QUESTIONS - len(asked)

    if len(exchanges) >= MAX_ROUNDS or len(issues) > remaining:
        return []

    proposed = {q.field: q.options for exchange in exchanges for q in exchange.questions}
    proposed.update({item.field: item.options for item in suggestions if item.options})
    questions = []

    for index, issue in enumerate(issues[:2], len(asked) + 1):
        field = issue.field
        options = options_for(issue, scope, proposed.get(field, []), markets)
        text = QUESTIONS[field]

        if field == "role" and scope.role:
            text = f"Which specific role or discipline do you mean by “{scope.role}”?"

        if issue.reason == "region":
            text = f"Which city, or should I search all of {scope.location}?"

        if field == "location" and scope.location == "Silicon Valley":
            text = "Which city in Silicon Valley should I search?"
            options = [
                "San Jose, California",
                "Palo Alto, California",
                "Mountain View, California",
                "Other",
            ]

        if field in asked:
            examples = " or ".join(options[:-1][:2])
            text = f"{text} Choose one specific answer"
            if examples:
                text += f" such as {examples}"
            text += " or enter your own."

        questions.append(Question(id=f"q{index}", field=field, text=text, options=options))

    return questions
