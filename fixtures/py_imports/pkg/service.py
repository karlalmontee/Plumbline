"""Service module with absolute, aliased, relative, and external imports."""

import json
from pathlib import Path

import pkg.sub.helpers as helpers_mod
from .sub.helpers import helper as help_fn


class AuthService:
    def run(self) -> str:
        return json.dumps({"a": help_fn(), "b": helpers_mod.helper(), "p": str(Path("."))})
