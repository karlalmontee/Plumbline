"""Flask route definitions calling service functions."""

from flask import Blueprint, Flask

from web.service import create_order, get_user

app = Flask(__name__)
bp = Blueprint("orders", __name__)


@app.route("/health")
def health_check() -> str:
    return "ok"


@bp.route("/orders", methods=["POST"])
def flask_create_order() -> dict[str, str]:
    return create_order("widget")


@bp.get("/users/<int:user_id>")
def flask_get_user(user_id: int) -> dict[str, int]:
    return get_user(user_id)
