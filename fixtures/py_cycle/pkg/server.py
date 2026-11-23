"""Web framework application entry point."""

from fastapi import FastAPI

from pkg.core import base_token


def create_app() -> object:
    app = FastAPI()
    return app


def status_token() -> str:
    return base_token()
