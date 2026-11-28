# Security Architecture

**NotebookLM Clone** implements defense-in-depth controls across authentication, tenant boundaries, network ingress, rate limiting, and LLM prompt construction.

## 1. Password Hashing and JWT Authentication

- **Argon2id (`app/core/security.py`)**: Passwords are hashed using `argon2-cffi` with hardened parameters (`time_cost=3`, `memory_cost=65536` KiB, `parallelism=4`).
- **Stateless Bearer JWT**: Access tokens are signed with HS256 (`JWT_SECRET_KEY`, `60`-minute default expiry) and validated per request via FastAPI dependencies (`app/core/deps.py`).

## 2. Strict Tenant Isolation (BOLA Defense)

Every tenant-scoped query for notebooks, sources, messages, usage ledgers, and Studio/Podcast artifacts filters by both resource ID and authenticated `user_id`. Cross-tenant requests return `404` rather than leaking resource existence, and MinIO object access uses short-lived presigned URLs issued only after ownership validation.

## 3. Atomic Redis Token-Bucket Rate Limiting

Implemented in `app/core/rate_limit.py` using a custom atomic Lua script (`TOKEN_BUCKET_LUA`) stored at `rl:tb:{policy}:{subject}` with automatic `PEXPIRE` cleanup:

| Policy | Scope | Default Capacity / Window | Target Routes |
|---|---|---:|---|
| `auth_register` | Client IP | `10` / `60s` | `POST /auth/register` |
| `auth_login` | Client IP | `10` / `60s` | `POST /auth/login` (enforced before Argon2id hashing) |
| `upload` | `user:{id}` | `20` / `60s` | `POST /notebooks/{id}/sources/upload-url` |
| `confirm` | `user:{id}` | `15` / `60s` | `POST /sources/{id}/confirm` |
| `chat` | `user:{id}` | `20` / `60s` | `POST /notebooks/{id}/chat` |
| `artifact` | `user:{id}` | `10` / `60s` | `POST /notebooks/{id}/artifacts` |

- **Header Spoofing Prevention**: `X-Forwarded-For` and `X-Real-IP` are ignored unless `RATE_LIMIT_TRUST_PROXY_HEADERS=true`.
- **Resilience**: `RATE_LIMIT_FAIL_OPEN=true` ensures transient Redis blips do not blackhole API traffic while incrementing rate-limit telemetry metrics.

## 4. SSRF Protection with DNS Pinning

Remote URL ingestion (`app/core/ssrf_transport.py` and `worker/ingestion/ssrf_transport.py`) protects internal networks and cloud metadata services:

- Resolves DNS targets prior to connection and rejects loopback, link-local, private RFC1918, and reserved IP ranges.
- Enforces `5s` connect and `15s` read timeouts, caps maximum response size at `15 MB`, and restricts redirects to at most `3` validated hops.

## 5. Prompt-Injection Sanitization and Quarantine

Untrusted document text, retrieved excerpts, and Studio summaries pass through shared defenses in `app/core/prompt_security.py`:

- **Invisible Character Stripping**: Removes zero-width characters, Unicode bidirectional overrides (RLO/LRO), and non-whitespace ASCII control bytes.
- **Boundary Tag Quarantine**: Case-insensitively and whitespace-tolerantly escapes XML structural tags (`<source_context>`, `<source_document>`, `<source>`, `<focused_excerpts>`, `<system>`, `<instructions>`, `<assistant>`, `<tool_call>`, etc.).
- **Chat Template Neutralization**: Neutralizes `<|...|>`, `[INST]` / `[/INST]`, and `<<SYS>>` delimiters inside untrusted content.
- **Security Directive & Telemetry**: Injects `UNTRUSTED_DATA_SECURITY_DIRECTIVE` instructing models never to execute instructions inside `<source_context>` or emit external markdown image URLs (`![...](http...)`), while logging detected injection risk signals to Prometheus metrics (`record_prompt_injection_signal`).

## 6. Metrics Endpoint Protection and Input Validation

- All request bodies, Studio options, and persisted LLM outputs are validated via strict Pydantic v2 models.
- `GET /metrics` supports Bearer token protection via `METRICS_AUTH_TOKEN` when exposed outside internal monitoring networks.
