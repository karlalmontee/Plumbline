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

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `ALLOWED_HOSTS` | `github.com` | Comma-separated hosts accepted for repository URLs. Exact match only: no subdomains, IPs or ports. |

## Repository URL rules (`plumbline.security.url_validator`)

Only `https://<allowed-host>/<owner>/<repo>[.git][/]` is accepted; it is canonicalised to
lower-case `https://<host>/<owner>/<repo>`. Rejected with a stable reason code: non-HTTPS schemes,
userinfo, any explicit port, IP literals in any notation, lookalike or sub-domains, percent-encoding,
backslashes, whitespace/control characters, query strings, fragments, dot segments and extra path
segments. Before fetching, `ensure_public_resolution` requires every DNS answer to be globally
routable (blocks loopback, private, link-local/metadata, CGNAT and reserved ranges).
