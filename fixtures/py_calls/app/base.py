"""Base service hierarchy for inheritance resolution tests."""


class RootService:
    def audit(self, event: str) -> str:
        return f"audit:{event}"

    @classmethod
    def from_env(cls) -> "RootService":
        return cls()


class BaseService(RootService):
    def validate(self, payload: str) -> bool:
        return len(payload) > 0

    def describe(self) -> str:
        return "base-service"
