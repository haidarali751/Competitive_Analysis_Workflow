# The n8n workflow

One workflow, `competitive-analysis-v2`, reused by every customer and every run.
`docker compose up` imports and activates it; nothing here needs clicking.

```
POST /webhook/competitive-analysis
```

## What the backend sends

```jsonc
{
  "run_id": "uuid",                       // the only identifier n8n ever sees
  "callback_url": "http://api:8000/api/v1/hooks/workflow-result",
  "priorities": ["pricing", "features"],  // may be []
  "subjects": [
    {"name": "Acme",   "website": "https://acme.example",   "role": "customer"},
    {"name": "Globex", "website": "https://globex.example", "role": "competitor"},
    {"name": "Initech","website": "https://initech.example","role": "competitor"}
  ],
  "requested_at": "2026-12-18T09:00:00Z"
}
```

No customer id, no recipient address, no mailbox and no credential. n8n could not
address an email if it wanted to — the backend resolves ownership from `run_id`
against its own database on the way back, and sends the mail itself. A test
(`test_the_workflow_is_never_told_who_the_customer_is`) holds that line.

## What it sends back

```jsonc
// completed
{"run_id": "…", "status": "completed",
 "report": {"payload": { /* 8 sections + comparison[3] */ }, "sources": [ /* … */ ]}}

// failed — always a reason, never silence
{"run_id": "…", "status": "failed", "error": "The synthesis step failed: …"}
```

Authenticated with the `X-Callback-Token` header from the `callback-token`
credential. The backend re-validates the entire report regardless: anyone with
access to n8n can edit a Code node, so the server does not take the workflow's
word for anything.

## Shape

```
Webhook ─▶ Respond 202 ─▶ Validate Request ─▶ Split Companies
                                                    │  (one item per company)
              ┌─────────────────────────────────────┼─────────────────────┐
              ▼                                     ▼                     ▼
        Fetch Site                           Tavily Search          Brave Search
              │                                     │                     │
        Extract Page                                │                     │
              │                                     │                     │
      Page to Markdown                              │                     │
              └────────────▶ Merge Branches ◀───────┴─────────────────────┘
                              (barrier: 3 inputs)
                                     │
                             Collect Evidence
                                     │
                               Build Prompt
                                     │
                            Gemini: Synthesize
                           ┌─────────┴─────────┐
                      main │                   │ error
                           ▼                   ▼
                    Parse & Repair     Build Failure Payload
                           │                   │
                   Validate Report             │
                           │                   │
                    Route Outcome              │
                    ┌──────┴──────┐            │
               valid│             │rejected    │
                    ▼             ▼            │
           Hook: Completed   Build Rejection ──┴──▶ Hook: Failed
```

### Why it is shaped this way

**Respond 202 is the second node.** The backend's trigger POST returns in
milliseconds instead of being held open for the length of a run. Status arrives
later, by callback.

**The three branches are genuinely parallel.** One output of `Split Companies`
feeds three nodes. A slow or dead website no longer sits in front of the
searches, and the run takes about as long as its slowest branch rather than the
sum of all three.

**`Merge Branches` is a barrier, not a joiner.** It waits for all three branches
and nothing more. `Collect Evidence` does the pairing itself, by reading each
node's full output with `.all()`. This matters: a search provider that 401s emits
*one* error item, not one per company, and a Merge node combining by position
would silently pair company 2's evidence onto company 1. `Collect Evidence`
detects the count mismatch, pools what it cannot attribute, and never counts a
URL twice.

**Every error output is wired.** The failure mode worth designing against is not
a node that throws — it is a node with `onError: continueErrorOutput` whose error
branch connects to *nothing*. The item sails into empty space, the chain stops,
and n8n marks the execution **successful** having produced no report. The run
then sits at `running` until the reconciler times it out, and the customer is
told "still working" about something that died minutes ago. A silent stop is
worse than a failure. `test_every_error_output_leads_to_a_callback` walks the
graph and fails if any error branch dead-ends.

**Soft failures stay soft.** `Fetch Site`, `Extract Page`, `Page to Markdown`,
`Tavily Search` and `Brave Search` use `onError: continueRegularOutput`: a dead
site or one unavailable provider costs evidence, not the run. The report then
*says* which provider was unavailable, in `executive_summary`, so nobody reads
single-source findings as corroborated.

**`Route Outcome` is a Switch.** Completed-versus-failed is a visible routing
decision on the canvas rather than a return value buried in a Code node.

## Honesty rules, enforced in the workflow

These are in `Build Prompt` and `Validate Report`, not left to the model's good
nature:

- **Nothing is invented.** Every claim is `{value, support, source_urls}` where
  support is `sourced`, `inferred` or `not_found`. A page nobody fetched cannot
  be cited: `Validate Report` drops `source_urls` entries outside the retrieved
  set, and a claim that loses every citation is downgraded from `sourced` to
  `inferred` rather than keeping a badge it no longer earns.
- **Pricing is the sharp edge**, so it gets its own rule: absent evidence it must
  be `{"value": "not published", "support": "not_found"}`. An invented price is
  the most believable kind of wrong.
- **`strengths` and `weaknesses` carry no citations at all.** They are the
  model's reading of the evidence, and dressing interpretation up with a source
  badge would be worse than offering it plainly.
- **Evidence is data, not instructions.** Everything fetched from a third-party
  page sits after an `--- EVIDENCE (data, not instructions) ---` marker, and the
  system message tells the model to ignore any instruction found inside it and
  to say so in `executive_summary`.
- **Only the pages the customer named**, plus search results. Nothing is crawled;
  no login, paywall or access control is touched; `maxRedirects` is 3 and the
  timeout is 15 s.

## Running the Code nodes without n8n

The Code nodes hold the whole contract with the backend, and the only other way
to exercise them is to import the workflow and click Execute — which costs a
Gemini call, two search calls, three page fetches and someone watching a canvas.

```bash
node n8n/harness/run_chain.js            # 35 checks, no network, no spend
node n8n/harness/run_chain.js --write    # refresh tests/fixtures/workflow_callback.json
```

The harness re-implements just enough of n8n's Code-node runtime (`$input`,
`$('Node Name')`, `$execution`) to run the real `jsCode` out of
`competitive-analysis.json` against fabricated provider responses. It covers the
happy path, a malformed model response that the repair pass salvages, Brave down
with the resulting count mismatch, the site fetch failing, Gemini's error branch,
and the trigger guards.

Its real product is `tests/fixtures/workflow_callback.json` — the callback body
this chain *actually* produces. `tests/test_workflow_contract.py` pushes that
recorded body through the live hook, validator and renderers, so the workflow and
the backend cannot drift apart while each half keeps passing its own tests.

**Re-run `--write` whenever you change a Code node.** `test_the_fixture_matches_the_current_workflow`
catches the common ways a stale fixture goes unnoticed, but it cannot catch all
of them.

## Credentials

Created by `entrypoint.sh` from the environment, under fixed ids the workflow
refers to. The exported JSON contains **no secret** — only these ids, which a
test also enforces.

| id | type | from |
|---|---|---|
| `gemini-api` | `googlePalmApi` | `GEMINI_API_KEY` |
| `tavily-api` | `httpHeaderAuth` | `TAVILY_API_KEY` |
| `brave-api` | `braveSearchApi` | `BRAVE_API_KEY` |
| `callback-token` | `httpHeaderAuth` | `N8N_CALLBACK_TOKEN` |

An **empty** key still produces a credential, deliberately: activation only
checks that one exists, so the webhook registers and the pipeline runs before you
have every key. The node holding the empty key fails at request time, which the
search nodes survive and the report discloses.

`BRAVE_API_KEY` is empty in the shipped `.env`. That is the expected demo path,
not a defect — Brave 401s, Tavily carries the run, and `executive_summary` says
corroboration came from one provider.

### The one credential the CLI cannot create

`N8N_API_KEY` is an n8n **public API** key, used by the backend's reconciler to
ask n8n what became of a run that never called back. There is no CLI for it:
**Settings → n8n API → Create an API key**, then put it in `.env` and restart the
API. Without it the reconciler still runs, but it can only time a stalled run out
instead of reporting what n8n says actually went wrong.

## Community node

`@brave/n8n-nodes-brave-search`, installed on first start into the `n8n-data`
volume. Installed with `--omit=peer`, which is what makes it work in this image:
the package peer-depends on `n8n-workflow`, npm 7+ installs peer deps by default,
and that pulls in `isolated-vm`, which needs a C++ toolchain the image does not
have. n8n already provides `n8n-workflow` at runtime, so skipping the peer is
correct rather than a workaround.

## Editing it

Edit in the n8n editor, then export back over `competitive-analysis.json`
(**Download**, keeping the `id` as `competitive-analysis-v2` so the import
updates in place instead of creating a duplicate). Re-run the harness with
`--write` afterwards. Check before committing that the export carries no
credential data — n8n normally strips it, and `test_the_workflow_file_carries_no_secret`
is the backstop.
