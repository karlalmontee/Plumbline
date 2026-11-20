# apps/api

FastAPI backend for Plumbline: ingestion, parsing, graph, retrieval, investigator and verifier services.

## Development

```bash
cd apps/api
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

pytest          # tests
ruff check .    # lint
mypy            # strict type check (config in pyproject.toml)

uvicorn plumbline.api.app:create_app --factory --reload   # run locally
```

## Endpoints so far

| Route | Purpose |
|---|---|
| `GET /health` | Liveness |
| `GET /ready` | Readiness (503 with a structured error if a registered check fails) |

Every response carries an `X-Request-ID` header. Every error has the shape
`{"error": {"code", "message", "request_id"}}`.
