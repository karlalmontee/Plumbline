"""Unsupported framework sample (Django) — must be reported, never guessed."""

from django.http import JsonResponse


def django_ping(_request: object) -> object:
    return JsonResponse({"pong": True})
