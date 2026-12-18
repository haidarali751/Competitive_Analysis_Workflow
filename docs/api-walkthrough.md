# API walkthrough

Every call below, in order, with real request and response bodies. Base URL
`http://127.0.0.1:8082` for the composed stack.

There is no browser UI: this is a JSON API, and `GET /` says so with a pointer
to `/healthz`, `/api/v1/` and the docs. Every call below is `curl`, copy-pasteable
as written.

Responses are trimmed for length. Ids are UUIDs; the ones here are made up.

---

## Conventions

**Authentication.** Everything except `/healthz`, the hooks and the OAuth return
needs `Authorization: Bearer <access_token>`.

**Errors.** Every failure, from any layer, returns the same envelope:

```json
{
  "error": {
    "code": "NOT_FOUND",
    "message": "No analysis with that id.",
    "request_id": "9f1c7c3e-...",
    "details": null
  }
}
```

`request_id` also comes back as the `X-Request-ID` header and appears on the
matching log lines, so a user-visible failure can be traced without guessing.

**Someone else's id is a 404, never a 403.** A 403 would confirm the record
exists. See [Customer isolation](#9-customer-isolation-prove-it).

---

## 1. Health

```bash
curl -s http://127.0.0.1:8082/healthz
```

```json
{"status": "ok", "service": "competitive-analysis"}
```

**Liveness only** — it does not query the database, so a healthy answer means
the process is accepting requests, not that every dependency is reachable. The
container healthcheck polls this. Compose already gates the API on Postgres
being healthy, so a failing database shows up as a failing request with a real
error rather than as a false `ok` here.

---

## 2. Create a customer

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/identity/signup \
  -H 'Content-Type: application/json' \
  -d '{
        "email": "customer-a@example.com",
        "password": "correct-horse-battery-staple",
        "company_name": "Acme Corp"
      }'
```

```json
{
  "access_token": "H4sIAAAA...",
  "refresh_token": "cf3a9b2e...",
  "token_type": "Bearer",
  "expires_in": 900
}
```

The access token is a gzip-compressed, base64url-wrapped HS256 JWT. Compressing
it keeps the header small; the claims inside are ordinary (`iss`, `aud`, `sub`,
`iat`, `nbf`, `exp`, `jti`, `typ`, `tv`, `sid`) and all ten are validated on
every request.

Passwords are hashed with Argon2id. Signing in with an unknown email performs a
dummy verify, so the timing does not reveal whether an account exists.

```bash
# Later, with the same credentials:
curl -s -X POST http://127.0.0.1:8082/api/v1/identity/signin \
  -H 'Content-Type: application/json' \
  -d '{"email": "customer-a@example.com", "password": "correct-horse-battery-staple"}'
```

```bash
export TOKEN=<access_token>
curl -s http://127.0.0.1:8082/api/v1/identity/profile \
  -H "Authorization: Bearer $TOKEN"
```

```json
{
  "id": "503dfa99-ef78-4be7-9cf6-33a482f1d9cf",
  "email": "customer-a@example.com",
  "company_name": "Acme Corp",
  "is_active": true,
  "created_at": "2026-12-18T09:34:59.567383Z"
}
```

### Rotating the session

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/identity/session/refresh \
  -H 'Content-Type: application/json' \
  -d '{"refresh_token": "<refresh_token>"}'
```

Returns a **new pair** and retires the old refresh token. Presenting a retired
one is treated as theft: the whole token family is revoked and the customer's
`token_version` is bumped, which invalidates every outstanding access token at
once without a blocklist.

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/identity/session/revoke \
  -H 'Content-Type: application/json' \
  -d '{"refresh_token": "<refresh_token>"}'
```

---

## 3. Connect this customer's own email account

This is the part that makes the sender customer-specific. There is no shared
mailbox: the report leaves from the address the customer themselves authorised.

```bash
curl -s http://127.0.0.1:8082/api/v1/mailboxes/authorize \
  -H "Authorization: Bearer $TOKEN"
```

```json
{
  "authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?...",
  "expires_in": 600
}
```

Open that URL in a browser and grant consent. Things worth noting in it:

- **`scope=openid email https://www.googleapis.com/auth/gmail.send`** and
  nothing else. Sending is the only permission requested; the inbox is never
  readable. A test asserts the five mail-read scopes are absent.
- The sender address comes from the OIDC `userinfo` endpoint, not from Gmail's
  `users.getProfile` — the latter would require a mail-read scope for a value
  `openid email` already provides.
- **`state`** is `b64url(customer_id:nonce:expiry)` plus an HMAC, keyed by a
  value derived from the JWT secret through a *different* label. So a state
  string can never be replayed as an auth token, and a forged or expired one is
  rejected with `compare_digest` before any of it is trusted.

Google then redirects to `GOOGLE_REDIRECT_URI`, which renders a short
confirmation page. Back in the app:

```bash
curl -s http://127.0.0.1:8082/api/v1/mailboxes/current \
  -H "Authorization: Bearer $TOKEN"
```

```json
{
  "connected": true,
  "provider": "gmail",
  "sender_email": "customer-a@gmail.com",
  "scopes": "openid email https://www.googleapis.com/auth/gmail.send",
  "token_expires_at": "2026-12-18T10:28:00Z",
  "connected_at": "2026-12-18T09:40:11Z",
  "last_error": null
}
```

**No token, not even truncated.** Access and refresh tokens are encrypted with
Fernet at rest and never leave the server — not in a response, not in a log
line. Access tokens are refreshed with 60 seconds of headroom, and re-consent
keeps the stored refresh token when Google declines to send a new one.

```bash
curl -s -X DELETE http://127.0.0.1:8082/api/v1/mailboxes/current \
  -H "Authorization: Bearer $TOKEN"
```

> **The redirect path.** `GOOGLE_REDIRECT_URI` points at `/api/email/callback`,
> the one path this rebuild kept from its predecessor, purely because it is
> registered on a live OAuth client and Google matches redirect URIs exactly.
> The canonical path is `/api/v1/mailboxes/oauth/return`; both reach the same
> view. To retire the alias: add the new URI in the Google console, change the
> one line in `.env`, delete one `path()` from `config/urls.py`.

---

## 4. Submit an analysis

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/comparisons \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
        "company_name": "Linear",
        "company_website": "https://linear.app",
        "rival_one_name": "Asana",
        "rival_one_website": "https://asana.com",
        "rival_two_name": "Jira",
        "rival_two_website": "https://www.atlassian.com/software/jira",
        "recipient_email": "manager@acme.example",
        "priorities": ["pricing", "features"]
      }'
```

```json
{
  "id": "7d29ce10-7007-4448-996c-f3ce0e02dc06",
  "company_name": "Linear",
  "rival_one_name": "Asana",
  "rival_two_name": "Jira",
  "recipient_email": "manager@acme.example",
  "priorities": ["pricing", "features"],
  "status": "queued",
  "execution_id": "",
  "error_message": "",
  "dossier": null,
  "created_at": "2026-12-18T09:41:02.881Z"
}
```

`201` returns immediately: the n8n trigger happens on a background thread, so a
slow or unreachable n8n never holds the request open.

**`priorities`** is a closed vocabulary — `pricing`, `features`, `positioning`,
`target_customers`, `go_to_market`; at most five, case and duplicates forgiven.
An unknown value is rejected and the error names the allowed set. They are not
cosmetic: they add search terms during research *and* reweight the prompt, so
the evidence itself differs, not just the closing prose. Omitting them, or
sending `[]`, means no preference.

---

## 5. Watch the status

```bash
curl -s http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-... \
  -H "Authorization: Bearer $TOKEN"
```

`status` moves `queued → running → completed | failed`. `queued → completed`
directly is legal, because a fast callback can outrun the write that records
the trigger.

```json
{
  "id": "7d29ce10-7007-4448-996c-f3ce0e02dc06",
  "status": "completed",
  "execution_id": "18",
  "error_message": "",
  "dossier": {
    "id": "a41f...",
    "delivery_status": "not_sent",
    "delivered_at": null,
    "source_count": 12,
    "created_at": "2026-12-18T09:41:48.002Z"
  }
}
```

A failure always names its cause rather than going quiet:

```json
{
  "status": "failed",
  "error_message": "The synthesis step failed: ..."
}
```

**Run status and delivery status are separate columns**, so "analysis
completed, email failed" is representable rather than collapsing into one
misleading word.

List them all:

```bash
curl -s http://127.0.0.1:8082/api/v1/comparisons -H "Authorization: Bearer $TOKEN"
```

```json
{"comparisons": [ ... ], "total": 3}
```

Only this customer's. Always.

---

## 6. Read the report

```bash
curl -s http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-.../dossier \
  -H "Authorization: Bearer $TOKEN"
```

```jsonc
{
  "id": "a41f...",
  "comparison_id": "7d29ce10-...",
  "payload": {
    "executive_summary": "...",
    "company_overview": "...",
    "competitor_analysis": "...",
    "market_positioning": "...",
    "key_differentiators": "...",
    "strengths_weaknesses": "...",
    "opportunities_threats": "...",
    "recommendations": "1. ... 2. ... 3. ...",
    "comparison": [
      {
        "name": "Linear",
        "role": "customer",
        "profile":         {"value": "...", "support": "sourced",   "source_urls": ["https://linear.app"]},
        "target_customer": {"value": "...", "support": "sourced",   "source_urls": ["..."]},
        "key_features":    [{"value": "...", "support": "sourced", "source_urls": ["..."]}],
        "pricing":         {"value": "not published", "support": "not_found", "source_urls": []},
        "positioning":     {"value": "...", "support": "inferred",  "source_urls": []},
        "go_to_market":    {"value": "...", "support": "inferred",  "source_urls": []},
        "strengths":  ["..."],
        "weaknesses": ["..."]
      }
      // exactly three, exactly one with role "customer"
    ]
  },
  "sources": [
    {"url": "https://linear.app", "title": "Linear", "retrieved_at": "2026-12-18T09:41:20Z"}
  ],
  "delivery_status": "not_sent"
}
```

### How to read `support`

| value | means |
|---|---|
| `sourced` | the cited pages say this |
| `inferred` | the model's reading of the evidence |
| `not_found` | the evidence does not establish it |

Three rules make the badge worth something:

1. **Citations are allow-listed.** A `source_urls` entry that is not a page
   actually retrieved gets dropped.
2. **A claim that loses every citation is downgraded** from `sourced` to
   `inferred` — it cannot keep a badge it no longer earns.
3. **`strengths` and `weaknesses` carry no citations at all**, deliberately.
   They are interpretation, and a source badge on interpretation is the most
   believable kind of wrong.

Pricing is treated as the sharp edge: absent evidence it reads
`{"value": "not published", "support": "not_found"}` rather than a guess.

If a search provider was unavailable, `executive_summary` says so, so
single-source findings are never read as corroborated.

### The same report as a page and as a PDF

```bash
curl -s  http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-.../dossier.html \
  -H "Authorization: Bearer $TOKEN" -o report.html

curl -s  http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-.../dossier.pdf \
  -H "Authorization: Bearer $TOKEN" -o report.pdf
```

Both are built from one shared body builder, so the email, the page and the PDF
cannot drift apart. The PDF embeds DejaVu Sans, so `₹`, en-dashes and curly
quotes render as themselves rather than as black boxes.

---

## 7. Send it, from the customer's own address

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-.../deliver \
  -H "Authorization: Bearer $TOKEN"
```

```json
{
  "comparison_id": "7d29ce10-...",
  "delivery_status": "sent",
  "sender_email": "customer-a@gmail.com",
  "recipient_email": "manager@acme.example",
  "provider_message_id": "1947f0e6c2b1a3d4",
  "delivery_error": null
}
```

The email is sent **by the backend**, never by n8n, through the customer's own
Gmail grant. The HTML report is the body and the PDF is attached.

Sending is explicit rather than automatic on completion, so a bounce never
looks like a failed analysis and can be retried on its own.

**A failed send is reported as failed.** The call still returns `200`, because
the request was handled — but the fields say what happened, and nothing claims
the mail went out:

```json
{
  "delivery_status": "failed",
  "sender_email": "customer-a@gmail.com",
  "delivery_error": "Gmail rejected the message: Invalid To header"
}
```

The analysis stays `completed`; only `delivery_status` is `failed`. If the PDF
fails to render, the email is still sent with the HTML body and the reason is
recorded in `delivery_error` — a missing attachment is better than no report.

Refusals happen in a fixed order, so each names its true cause: exists-and-yours
→ completed → report present → mailbox connected → recipient ≠ sender.

```json
{"error": {"code": "RECIPIENT_SAME_AS_SENDER",
           "message": "The recipient must differ from your connected sender address."}}
```

---

## 8. Re-run a failed analysis

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/comparisons/7d29ce10-.../dispatch \
  -H "Authorization: Bearer $TOKEN"
```

Only `failed` runs may be re-dispatched. A `completed` one is refused rather
than silently discarding a report someone may already have been emailed.

---

## 9. Customer isolation — prove it

Sign up a second customer, then use A's token against B's analysis:

```bash
curl -s -o /dev/null -w '%{http_code}\n' \
  http://127.0.0.1:8082/api/v1/comparisons/<B_ANALYSIS_ID> \
  -H "Authorization: Bearer $A_TOKEN"
# 404
```

Every read goes through one scoped queryset, `ComparisonQuerySet.owned_by()`,
so there is a single place where ownership is decided and no endpoint can
forget. The result is **404, not 403**: a 403 would confirm the record exists.

The same holds for `/dossier`, `/dossier.html`, `/dossier.pdf`, `/dispatch` and
`/deliver`. Customer A cannot cause customer B's mailbox to be used, because the
mailbox is looked up from the authenticated customer, never from anything in the
request.

**The caller never supplies a customer id.** Not in a body, not in a query
string. Identity comes from the signed token; ownership comes from the database.

---

## 10. The n8n callback

n8n posts the result back here. It is not a public endpoint in any useful sense:

```bash
curl -s -X POST http://127.0.0.1:8082/api/v1/hooks/workflow-result \
  -H 'Content-Type: application/json' \
  -H 'X-Callback-Token: <N8N_CALLBACK_TOKEN>' \
  -d '{"run_id": "7d29ce10-...", "status": "completed",
       "report": {"payload": { ... }, "sources": [ ... ]}}'
```

```json
{"status": "completed", "run_id": "7d29ce10-..."}
```

- **Authenticated before the body is parsed.** An anonymous caller gets `401`
  and learns nothing about the schema.
- `X-Callback-Token` or an `X-Signature` HMAC. With neither configured it
  **fails closed**.
- **The report is fully re-validated here.** Anyone with access to n8n can edit
  a Code node, so the server does not take the workflow's word for anything: 8
  non-empty sections, exactly 3 comparison entries, exactly one `customer`,
  every claim a `{value, support, source_urls}` object. A malformed report
  **fails the run** rather than storing a false success.
- **A replay is ignored, not double-counted:** `{"status": "ignored", "reason":
  "already final"}`, and exactly one report row survives.
- n8n is never told who the customer is. Ownership is resolved from `run_id`
  against the database on the way back.

Failures arrive the same way:

```json
{"run_id": "7d29ce10-...", "status": "failed", "error": "The synthesis step failed: ..."}
```

---

## 11. Runs that never call back

A callback is the fast path, not the only one. If n8n dies mid-run, or the
callback is rejected, nothing would ever arrive — so the backend also polls.

```bash
# On demand:
curl -s -X POST http://127.0.0.1:8082/api/v1/hooks/sweep-stalled \
  -H 'X-Callback-Token: <N8N_CALLBACK_TOKEN>'

# Or from a cron, or the loop the api starts for itself:
docker compose exec api python manage.py reconcile_runs --once
```

With `N8N_API_KEY` set it asks n8n's Executions API what actually happened:

| n8n says | result |
|---|---|
| `error`, `crashed`, `canceled` | `failed`, with n8n's own reason |
| `success` but no report arrived | `failed` — "finished without delivering a report" |
| still running | left alone |

Without the key it falls back to failing anything older than
`ANALYSIS_RUN_TIMEOUT_MINUTES`. A missing key costs accuracy, not liveness.

---

## 12. Rate limits

| Scope | Budget |
|---|---|
| identity (signup, signin, refresh) | 10/min |
| `hooks/workflow-result` | 60/min |
| `hooks/sweep-stalled` | 10/min |
| OAuth return | 20/min |

Over budget returns `429` in the same error envelope as everything else.
