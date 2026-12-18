# Competitive Analysis Workflow

A Django/DRF backend that runs AI competitive research through one reusable n8n
workflow, validates the result, renders it as JSON, a web page and a PDF, and
emails it **from each customer's own connected Gmail account**.

Python 3.13 · Django 5.2 · DRF 3.18 · PostgreSQL 16 · self-hosted n8n 3.6 ·
Gemini 3.5 Flash · Docker Compose · **223 tests**

---

## Architecture

```
                  ┌────────────────────────────────────────┐
  customer ──────▶│  Django API          127.0.0.1:8082    │
                  │  identity · comparisons · mailboxes    │
                  │  orchestration · delivery · foundation │
                  └──┬──────────────────▲──────────┬───────┘
                     │ trigger          │ callback │ Gmail API
                     │ (run id, names,  │ (token   │ (the customer's
                     │  sites, callback)│  or HMAC)│  own grant)
                     ▼                  │          ▼
                  ┌─────────────────────┴──┐   ┌───────────┐
                  │ n8n  one workflow      │   │ recipient │
                  │ sites + Tavily + Brave │   │ (separate │
                  │ + Gemini 3.5 Flash     │   │  address) │
                  └────────────────────────┘   └───────────┘
                     ▲                  │
                     └── reconciler ────┘  n8n Executions API
```

**n8n owns research and synthesis.** **The backend owns everything about the
customer**: who they are, what they may read, which mailbox sends, and whether a
report is good enough to store.

The workflow receives a run id, three company names and websites, a priority
list and a callback URL — **no customer id, no recipient address, no
credential**. Ownership is resolved from the run id against the database on the
way back, so an injected run id cannot route A's report to B. One workflow
serves every customer; there is no per-customer copy of anything.

---

## Run it

```bash
cp .env.example .env     # fill in the keys listed under Configuration
docker compose up -d
```

The n8n container imports the workflow, creates its credentials from the
environment, installs the community node it needs and activates itself; the API
applies migrations before serving. Nothing is clicked in the n8n editor.

```bash
docker compose ps                   # three containers, api and postgres healthy
docker compose logs api | grep -E "migrations applied|reconciler_started"
docker compose logs n8n | grep "\[setup\]"
# -> [setup] Active. Webhook: POST /webhook/competitive-analysis-v2
curl -s http://127.0.0.1:8082/healthz
# -> {"status": "ok", "service": "competitive-analysis"}
```

This is a JSON API with no browser UI: `GET /` returns a pointer to `/healthz`,
`/api/v1/` and the docs. Drive it with `curl` —
**[docs/api-walkthrough.md](docs/api-walkthrough.md)** is every call in order
with real request and response bodies.

| Service | Host | In the compose network |
|---|---|---|
| API | `127.0.0.1:8082` (`API_HOST_PORT`) | `http://api:8000` |
| n8n editor | `127.0.0.1:5678` (`N8N_HOST_PORT`) | `http://n8n:5678` |
| PostgreSQL | `127.0.0.1:5433` (`POSTGRES_HOST_PORT`) | `postgres:5432` |

Published on loopback only — this API holds auth secrets and a customer's Gmail
grant. Postgres uses **5433** on the host because a locally installed PostgreSQL
usually owns 5432. The Compose project is `competitive-analysis-workflow`, and
the production webhook is `POST /webhook/competitive-analysis-v2`.

Changing `API_HOST_PORT` also means updating `GOOGLE_REDIRECT_URI` **and** the
authorised redirect URI on the Google client — Google matches them exactly.

```bash
docker compose down        # stop, keep the data
docker compose down -v     # also delete the volumes
```

### Without Docker

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # .venv/bin/pip on macOS/Linux
.venv/Scripts/python manage.py migrate
.venv/Scripts/python manage.py runserver 127.0.0.1:8082
```

You then need your own PostgreSQL and n8n, and `PUBLIC_API_BASE_URL` must be an
address **n8n** can reach — it is the base n8n builds its callback from. Inside
compose that is `http://api:8000`, which the compose file sets for you.

---

## Configuration

`.env.example` lists every variable with a comment, as **names only, never
values**. `.env` is gitignored and must never be committed.

| Variable | Where to get it |
|---|---|
| `GEMINI_API_KEY` | <https://aistudio.google.com/apikey> — the free tier is enough |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google Cloud Console → Credentials → OAuth client (**Web application**) |
| `GOOGLE_REDIRECT_URI` | `http://127.0.0.1:8082/api/email/callback` — add this exact string to that client |
| `TAVILY_API_KEY` | <https://tavily.com> — free tier ≈ 1,000 searches/month |
| `BRAVE_API_KEY` | <https://brave.com/search/api/> — optional |
| `N8N_API_KEY` | n8n editor → Settings → n8n API. Optional; the CLI cannot create one |

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"   # AUTH_JWT_SECRET
python -c "import secrets; print(secrets.token_urlsafe(48))"   # DJANGO_SECRET_KEY
python -c "import secrets; print(secrets.token_hex(32))"       # N8N_CALLBACK_TOKEN
python -c "import secrets; print(secrets.token_hex(32))"       # N8N_CALLBACK_SECRET
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"  # EMAIL_ENCRYPTION_KEY
```

The Google OAuth client needs the **Gmail API** enabled, and while it is in
*Testing* mode each sender account must be added under **Audience → Test users**.

Django system checks (`foundation/checks.py`) validate configuration at boot
rather than letting it surface hours later as a mysterious 500: a missing or weak
`AUTH_JWT_SECRET`, an invalid Fernet key, or half a Google client pair stops
startup. A missing `EMAIL_ENCRYPTION_KEY`, callback token or callback secret is a
warning naming exactly what will not work.

**Degrading deliberately.** Without `GEMINI_API_KEY` the analysis fails with a
readable reason. With one search key missing the other carries the run and the
report says corroboration came from a single provider; with both missing the run
completes from the companies' own pages and says so. Without the Google keys,
analyses work and `/api/v1/mailboxes/authorize` returns
`503 EMAIL_NOT_CONFIGURED`. Without `N8N_API_KEY` the reconciler times stalled
runs out instead of reporting n8n's own reason.

---

## Connecting a customer's email account

There is no shared mailbox: the report leaves from the address the customer
themselves authorised, and the recipient is a separate address of their choosing.

1. `GET /api/v1/mailboxes/authorize` returns a Google consent URL.
2. The customer grants consent in a browser.
3. Google redirects to `GOOGLE_REDIRECT_URI`, which stores the grant against
   that customer.
4. `POST /api/v1/comparisons/{id}/deliver` sends the report **from their
   address**, by the backend, through their own grant.

- **`scope=openid email gmail.send`** and nothing else. Sending is the only
  permission requested; the inbox is never readable, and a test asserts the five
  mail-read scopes are absent.
- The sender address comes from the OIDC `userinfo` endpoint, not Gmail's
  `users.getProfile`, which would need a mail-read scope for a value
  `openid email` already provides.
- **`state`** is `b64url(customer_id:nonce:expiry)` plus an HMAC keyed by a value
  derived from the JWT secret through a *different* label, so a state string can
  never be replayed as an auth token. A forged or expired one is rejected with
  `compare_digest` before any of it is trusted.
- Tokens are Fernet-encrypted at rest and never appear in a response, not even
  truncated, nor in a log line.
- The caller never supplies a customer id: the mailbox is looked up from the
  authenticated token, so customer A cannot cause customer B's mailbox to send.

**Two-senders proof.** Sign up as A, connect Gmail A, run an analysis, send it.
Repeat as B with Gmail B. Compare the `From` headers: one workflow, two senders,
two isolated datasets. `tests/test_delivery.py` asserts this.

---

## API

Every response is JSON. Authenticated routes take `Authorization: Bearer
<access_token>`. Full captured bodies:
**[docs/api-walkthrough.md](docs/api-walkthrough.md)**.

| Identity | |
|---|---|
| `POST /api/v1/identity/signup` | create a customer |
| `POST /api/v1/identity/signin` | get a token pair |
| `POST /api/v1/identity/session/refresh` | rotate the pair |
| `POST /api/v1/identity/session/revoke` | sign out |
| `GET /api/v1/identity/profile` | who the token belongs to |

| Mailboxes | |
|---|---|
| `GET /api/v1/mailboxes/authorize` | start Google consent |
| `GET /api/v1/mailboxes/oauth/return` | consent returns here |
| `GET /api/v1/mailboxes/current` | the connected sender (never a token) |
| `DELETE /api/v1/mailboxes/current` | disconnect |

| Comparisons | |
|---|---|
| `POST /api/v1/comparisons` | submit and trigger the workflow |
| `GET /api/v1/comparisons` | your analyses |
| `GET /api/v1/comparisons/{id}` | one analysis and its status |
| `GET /api/v1/comparisons/{id}/dossier` | the report, as JSON |
| `GET /api/v1/comparisons/{id}/dossier.html` | the report, as a page |
| `GET /api/v1/comparisons/{id}/dossier.pdf` | the report, as a PDF |
| `POST /api/v1/comparisons/{id}/dispatch` | re-run a failed analysis |
| `POST /api/v1/comparisons/{id}/deliver` | email it, from your account |

| Hooks and health | |
|---|---|
| `POST /api/v1/hooks/workflow-result` | n8n's callback |
| `POST /api/v1/hooks/sweep-stalled` | fail runs that never called back |
| `GET /healthz` | liveness (no database query) |

Plus `/api/email/callback`, mounted purely as Google's redirect target because
that exact URI is registered on a live OAuth client; the canonical path is
`/api/v1/mailboxes/oauth/return` and both reach the same view.

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/comparisons \
  -H 'Content-Type: application/json' -H "Authorization: Bearer $TOKEN" \
  -d '{"company_name":"Linear","company_website":"https://linear.app",
       "rival_one_name":"Asana","rival_one_website":"https://asana.com",
       "rival_two_name":"Jira","rival_two_website":"https://www.atlassian.com/software/jira",
       "recipient_email":"manager@acme.example",
       "priorities":["pricing","features"]}'
```

`201` returns immediately — n8n is triggered on a background thread, so a slow
or unreachable n8n never holds the request open. `status` moves
`queued → running → completed | failed`; `queued → completed` directly is legal,
because a fast callback can outrun the write that records the trigger.

**`priorities`** is a closed vocabulary — `pricing`, `features`, `positioning`,
`target_customers`, `go_to_market`; at most five. They add search terms during
research *and* reweight the prompt, so the evidence itself differs.

Every claim in the report carries `{value, support, source_urls}`:

```jsonc
"pricing":     {"value": "not published", "support": "not_found", "source_urls": []},
"positioning": {"value": "...",           "support": "inferred",  "source_urls": []},
"profile":     {"value": "...",           "support": "sourced",
                "source_urls": ["https://linear.app"]}
```

Delivery reports what actually happened. A failed send still returns `200` — the
request was handled — but `delivery_status` is `failed`, `delivery_error` names
the reason, and nothing claims the mail went out. The analysis stays
`completed`: run status and delivery status are separate columns, so "analysis
completed, email failed" is representable rather than collapsing into one
misleading word.

Another customer's id is **404 on every per-analysis route**, not 403 — a 403
would confirm the record exists.

### Errors

```json
{"error": {"code": "RECIPIENT_SAME_AS_SENDER",
           "message": "The recipient must differ from your connected sender address.",
           "request_id": "3f9c1a7e", "details": null}}
```

`request_id` also appears in the logs for that request.

| Status | Codes |
|---|---|
| 400 | `INVALID_PAYLOAD` · `PASSWORD_TOO_WEAK` · `OAUTH_STATE_INVALID` · `OAUTH_CODE_MISSING` |
| 401 | `INVALID_CREDENTIALS` · `UNAUTHORIZED` · `TOKEN_INVALID` · `TOKEN_REVOKED` · `SESSION_TOKEN_INVALID` · `SESSION_TOKEN_EXPIRED` · `SESSION_REUSE_DETECTED` · `CALLBACK_UNAUTHENTICATED` |
| 403 | `FORBIDDEN` |
| 404 | `RUN_NOT_FOUND` · `DOSSIER_NOT_READY` · `NOT_FOUND` |
| 409 | `EMAIL_ALREADY_REGISTERED` · `RUN_NOT_RETRYABLE` · `RUN_NOT_COMPLETED` · `MAILBOX_NOT_CONNECTED` · `MAILBOX_REAUTH_REQUIRED` |
| 413 | `PAYLOAD_TOO_LARGE` — over 4 MiB, rejected before parsing |
| 422 | `VALIDATION_ERROR` (fields in `details`) · `RECIPIENT_SAME_AS_SENDER` |
| 429 | `RATE_LIMITED` — identity 10/min, result hook 60/min, sweep 10/min, OAuth return 20/min |
| 500 | `DOSSIER_RENDER_FAILED` · `INTERNAL_ERROR` (detail goes to the logs, not the response) |
| 502 | `EMAIL_SEND_FAILED` · `OAUTH_EXCHANGE_FAILED` |
| 503 | `EMAIL_NOT_CONFIGURED` · `MAILBOX_CREDENTIAL_UNREADABLE` |

---

## The n8n workflow

One workflow, three parallel research branches, a barrier, a Switch on the
outcome and wired error outputs. Detail: **[n8n/README.md](n8n/README.md)**.

```
Webhook ─▶ Respond 202 ─▶ Validate ─▶ Split Companies
                                            │
              ┌─────────────────────────────┼──────────────────┐
         Fetch Site                    Tavily Search      Brave Search
              │                             │                  │
        Extract Page                        │                  │
              │                             │                  │
      Page to Markdown ──▶ Merge Branches ◀─┴──────────────────┘
                               │  (barrier, 3 inputs)
                        Collect Evidence ─▶ Build Prompt ─▶ Gemini
                                              ┌────────────┴────────────┐
                                        Parse & Repair        Build Failure
                                              │                   Payload
                                       Validate Report                │
                                              │                       │
                                        Route Outcome                 │
                                        ┌─────┴─────┐                 │
                                 Hook: Completed   Build Rejection ───┴──▶ Hook: Failed
```

Three things there are load-bearing:

- **`Respond 202` is the second node**, so the trigger POST returns in
  milliseconds instead of being held open for the length of a run.
- **The Merge node is a barrier, not a joiner.** A search provider that 401s
  emits *one* error item, not one per company, so a Merge combining by position
  would pair company 2's evidence onto company 1. `Collect Evidence` detects the
  count mismatch, pools what it cannot attribute, and never counts a URL twice.
- **Every error output is wired to a callback.** An `onError` branch connected to
  nothing does not fail loudly — the item goes nowhere, the chain stops, and n8n
  marks the execution *successful* having produced no report.
  `test_every_error_output_leads_to_a_callback` walks the graph and fails if any
  error branch dead-ends.

Soft failures stay soft: a dead website or one unavailable provider costs
evidence, not the run, and the report says so in its summary so single-source
findings are never read as corroborated.

### Testing the Code nodes without n8n

```bash
node n8n/harness/run_chain.js          # 35 checks, no network, no spend
```

The harness runs the real `jsCode` out of the workflow JSON against fabricated
provider responses. Its product is `tests/fixtures/workflow_callback.json` — the
callback body the chain actually produces — which
`tests/test_workflow_contract.py` pushes through the live hook, validator and
renderers, making "what n8n sends is what the backend accepts" an asserted fact.

---

## How it is built

Six Django apps, each named for what it owns. Every service, store, renderer,
transport, middleware and validator is a class with a base class above it; the
layering is **view → service → store → model**.

```
config/        settings (base/dev/test), the whole URL table
foundation/    AppError + error envelope, middleware, BaseStore, BaseService,
               StateMachine, SecretsBox, ThreadTaskRunner, throttles,
               credential-redacting log filter, system checks
identity/      Customer, SessionToken, Argon2 hashing, the JWT codec,
               DRF authentication, signup/signin/session services
comparisons/   Comparison + Dossier, the run state machine, the dossier
               validator, one shared body builder feeding the email, the page
               and the PDF, and the eight comparison endpoints
orchestration/ n8n client, trigger envelope, hook authenticator, result
               ingestor, execution reconciler
mailboxes/     per-customer sender accounts and the OAuth linking service
delivery/      MailTransport (ABC) and GmailTransport; Google OAuth client
n8n/           the workflow JSON, the container entrypoint, a Code-node harness
tests/         223 tests
```

**Status, two ways.** The callback is the fast path: n8n posts the finished
report straight to `/api/v1/hooks/workflow-result`, so a completed run is visible
in milliseconds and nothing wastes requests asking "are you done yet". But a
callback is only the happy path — a run that dies, or whose callback is
rejected, would sit at `running` with nobody asking. So `ExecutionReconciler`
also polls n8n's Executions API for runs that went quiet. Callback for latency,
polling for truth.

**The callback is not trusted.** It is authenticated before the body is parsed,
by `X-Callback-Token` or an `X-Signature` HMAC, and fails closed with neither
configured. The report is then fully re-validated server-side — anyone with
access to n8n can edit a Code node — and a replay is ignored rather than
double-counted.

**Isolation in one place.** Every read goes through
`ComparisonQuerySet.owned_by(customer)`, so ownership is decided in a single
place and no endpoint can forget it.

**Nothing is invented.** Citations are checked against the pages actually
retrieved, and a claim that loses its citations is downgraded from `sourced` to
`inferred` rather than keeping a badge it no longer earns. `strengths` and
`weaknesses` carry no citations at all, deliberately: they are interpretation,
and a source badge on interpretation is the most believable kind of wrong.
Absent evidence, pricing reads "not published".

**Secrets stay out of logs.** A redacting filter rewrites tokens, keys and
`Authorization` headers on the way out, and a test asserts no value from `.env`
appears anywhere else in the tree.

### Tests

```bash
.venv/Scripts/python -m pytest          # 223 passed
```

Hermetic: SQLite in memory, no network, no Gmail, no model provider.

| File | | Covers |
|---|---:|---|
| `test_reconciler.py` | 26 | polling verdicts, the timed fallback, fresh runs left alone |
| `test_hooks.py` | 24 | auth before parsing, replay ignored, malformed report fails the run |
| `test_mailboxes.py` | 24 | scope guard, forged and expired state, no token in any response |
| `test_redaction.py` | 24 | secrets never survive a log line; error codes always do |
| `test_rendering.py` | 23 | shared body builder, escaping, `not_found` claims |
| `test_workflow_contract.py` | 22 | the workflow's real output through the real backend; graph invariants |
| `test_identity.py` | 20 | rotation, **refresh-reuse revokes the family**, enumeration parity, lockout |
| `test_comparisons.py` | 18 | submission, the state machine, every priority case |
| `test_delivery.py` | 15 | **two customers send from their own addresses**, failures recorded truthfully |
| `test_isolation.py` | 9 | another customer's id is 404 on every route |
| `test_pdf.py` | 9 | DejaVu embedded, `₹` renders, filename header injection |
| `test_root.py` | 6 | `/` describes the service; no UI route, no stray HTML |
| `test_no_secret_leaks.py` | 3 | no value from `.env` appears in any other file |

Against the compose PostgreSQL instead of SQLite, which is what proves the
migrations and JSON columns behave on the real backend:

```bash
DATABASE_URL="postgresql://app_user:app_pass@127.0.0.1:5433/competitive_analysis_db" \
RECONCILER_ENABLED=false AUTH_RATE_LIMIT="1000/minute" \
  .venv/Scripts/python -m pytest --ds=config.settings.dev
```

The two overrides are not papering over anything: `config.settings.test` disables
throttling and the reconciler loop and `config.settings.dev` does not, so without
them the identity tests meet the real 10/minute limit and a background reconciler
races the test database.

---

## Not included

Stated rather than quietly skipped: no Celery or Redis (a thread pool and a
management command cover the background work at this scale), no OpenAPI document
(the route tables above and the walkthrough are the contract; the n8n canvas is
the workflow's), no browser UI, no billing, no roles or teams, no continuous
monitoring, no public deployment.
