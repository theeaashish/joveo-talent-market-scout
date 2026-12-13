from typing import Annotated, Literal

from pydantic import AfterValidator, Field

from app.agent.schemas.intake import Contract, Exchange, Question, Text

Answer = Annotated[Text, AfterValidator(str.strip), Field(max_length=240)]


class Selection(Contract):
    """Structured option selection submitted in response to a clarification question."""

    option: Answer
    text: Answer | None = None


class ClarificationResponse(Contract):
    """Caller payload answering a pending clarification interrupt."""

    kind: Literal["clarification"]
    pause_id: str
    answers: dict[str, Answer | Selection]


class Clarification(Contract):
    """Interrupt payload describing pending clarification questions and expiry."""

    kind: Literal["clarification"] = "clarification"
    pause_id: str
    questions: list[Question]
    expires_at: str | None

    def validate_response(self, payload: object) -> Exchange:
        """Validate a caller clarification payload and convert it into a recorded Exchange."""
        response = ClarificationResponse.model_validate(payload)

        if response.pause_id != self.pause_id:
            raise ValueError("This answer belongs to another pause")

        if response.answers.keys() != {q.id for q in self.questions}:
            raise ValueError("Answer exactly the pending questions")

        answers = {}

        for question in self.questions:
            answer = response.answers[question.id]

            if isinstance(answer, Selection):
                if answer.option not in question.options:
                    raise ValueError("Unknown option")

                if answer.option == "Other":
                    if not answer.text:
                        raise ValueError("Provide a custom answer for Other")
                    answer = answer.text
                else:
                    if answer.text is not None:
                        raise ValueError("Custom text requires Other")
                    answer = answer.option

            if answer.casefold() == "other":
                raise ValueError("Provide a custom answer for Other")

            answers[question.id] = answer

        return Exchange(pause_id=self.pause_id, questions=self.questions, answers=answers)
