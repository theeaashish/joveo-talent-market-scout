from secrets import compare_digest
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import get_settings
from app.core.exceptions import UnauthorizedError


def owner_id(
    auth: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> str:
    """Authenticate a bearer token against configured API_TOKENS and return its owner ID."""
    if auth and auth.credentials.isascii():
        for owner, token in get_settings().API_TOKENS.items():
            if compare_digest(token.get_secret_value(), auth.credentials):
                return owner

    raise UnauthorizedError("A valid bearer token is required.")


Owner = Annotated[str, Depends(owner_id)]
