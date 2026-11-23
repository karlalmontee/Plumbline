"""Backend service functions called by FastAPI and Flask route handlers."""


def get_user(user_id: int) -> dict[str, int]:
    return {"id": user_id}


def create_order(item: str) -> dict[str, str]:
    return {"item": item, "status": "created"}
