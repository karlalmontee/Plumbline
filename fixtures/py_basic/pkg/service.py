"""Service classes with decorators, async methods and nested helpers."""

from dataclasses import dataclass


@dataclass
class AuthService:
    """Handles user login."""

    issuer: str

    def login(self, username: str) -> str:
        """Issue a token for username."""

        def normalize(raw: str) -> str:
            return raw.strip().lower()

        return f"{self.issuer}:{normalize(username)}"

    async def refresh(self, token: str) -> str:
        """Refresh an existing token asynchronously."""
        return f"refreshed:{token}"

    @classmethod
    def default(cls) -> "AuthService":
        return cls(issuer="plumbline")

    @staticmethod
    def is_valid_issuer(name: str) -> bool:
        return bool(name)
