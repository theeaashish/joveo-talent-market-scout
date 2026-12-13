"""Authenticate keyset positions without exposing the owner or filter values."""

import base64
import hmac
import json
from dataclasses import dataclass, field

from app.modules.research.service import InvalidInput


@dataclass(frozen=True)
class Cursor:
    """HMAC-signed keyset pagination cursor bound to a fixed query context."""

    secret: bytes = field(repr=False)
    context: tuple[str | None, ...]

    def encode(self, position: str) -> str:
        """Encode and sign a pagination position token for the cursor context."""
        message = json.dumps([1, self.context, position], separators=(",", ":")).encode()
        signature = hmac.digest(self.secret, message, "sha256")

        return base64.urlsafe_b64encode(signature + position.encode()).rstrip(b"=").decode()

    def decode(self, token: str) -> str:
        """Verify an incoming cursor token and return its embedded position."""
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
            position = raw[32:].decode()

            # Compare the canonical encoding too, rejecting alternate padding and trailing bits.
            if position and hmac.compare_digest(self.encode(position), token):
                return position
        except ValueError:
            pass

        raise InvalidInput("Invalid pagination cursor.")
