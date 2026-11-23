"""FastAPI route definitions calling service functions."""

from fastapi import APIRouter, FastAPI

from web.service import create_order, get_user

app = FastAPI()
router = APIRouter(prefix="/v1")


@app.get("/users/{user_id}")
async def read_user(user_id: int) -> dict[str, int]:
    return get_user(user_id)


@router.post("/orders")
def submit_order(item: str) -> dict[str, str]:
    return create_order(item)


@router.api_route("/items", methods=["GET", "POST"])
def handle_items() -> dict[str, str]:
    return {"ok": "yes"}
