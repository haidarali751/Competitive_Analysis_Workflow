#!/bin/sh
# Brings n8n up ready to run: installs the community nodes the workflow needs,
# starts the server, then creates its credentials from environment variables,
# imports the workflow and activates it against the live instance.
#
# The order matters and is not the obvious one - see the comment above
# `n8n start` below. Setting up first and starting second cannot work on a
# fresh volume, because storing a credential needs an encryption key that only
# a running server creates.
#
# The goal is that `docker compose up` produces a working pipeline with no
# clicking in the editor. Everything here is idempotent, so a restart updates
# in place rather than piling up duplicates.
#
# Invoked as `sh /workflows/entrypoint.sh` so the file does not need its exec
# bit set, which a Windows bind mount does not reliably carry.
set -e

WORKFLOW=/workflows/competitive-analysis.json
WORKFLOW_ID=competitive-analysis-v2
NODES_DIR=/home/node/.n8n/nodes
N8N_LOCAL="http://127.0.0.1:${N8N_PORT:-5678}"

# True once n8n is serving the workflow's PRODUCTION webhook.
#
# Probed with GET, not POST, on purpose. A POST would register as a real
# execution: the trigger payload would fail `Validate Request`, costing nothing
# but leaving a failed run at the top of the executions list on every single
# container start - which is exactly what someone opening the editor to check
# the stack should not be greeted by.
#
# n8n distinguishes the two cases in the body of its 404, so GET is enough:
#   registered, wrong method -> "not registered for GET requests"
#   no such path             -> "The requested webhook ... is not registered"
# BusyBox wget cannot read a body off an error status (no --content-on-error),
# so this uses node, which the image always has.
webhook_registered() {
  node -e '
    const http = require("http");
    const req = http.get(process.argv[1], (res) => {
      let body = "";
      res.on("data", (c) => { body += c; });
      res.on("end", () => {
        process.exit(/not registered for GET requests/.test(body) ? 0 : 1);
      });
    });
    req.on("error", () => process.exit(1));
    req.setTimeout(5000, () => { req.destroy(); process.exit(1); });
  ' "$N8N_LOCAL/webhook/$WORKFLOW_ID" 2>/dev/null
}

# The image's own entrypoint does this before starting n8n; overriding the
# entrypoint means doing it here or losing custom CA support.
if [ -d /opt/custom-certificates ]; then
  echo "[setup] Trusting custom certificates from /opt/custom-certificates."
  export NODE_OPTIONS="--use-openssl-ca $NODE_OPTIONS"
  export SSL_CERT_DIR=/opt/custom-certificates
  c_rehash /opt/custom-certificates
fi

# --- community nodes --------------------------------------------------------
# The Brave Search node ships outside n8n, so without this the canvas shows an
# unrecognised node type and the workflow refuses to activate.
#
# --omit=peer is what makes this work at all. The package itself has no
# dependencies, but it peer-depends on n8n-workflow, and npm 7+ installs peer
# deps by default - that pulls in isolated-vm, which needs python3/make/g++ to
# compile and fails in this image. n8n already provides n8n-workflow at runtime,
# so skipping the peer is correct, not a workaround.
#
# $NODES_DIR lives in the n8n-data volume, so this is a one-time cost rather
# than something paid on every start.
if [ -n "$N8N_EXTRA_NODES" ]; then
  mkdir -p "$NODES_DIR"
  for pkg in $N8N_EXTRA_NODES; do
    if [ -d "$NODES_DIR/node_modules/$pkg" ]; then
      echo "[setup] $pkg already installed."
    else
      echo "[setup] Installing $pkg (first start only, takes a minute)"
      # Never fatal: a node that will not install should not cost you the
      # editor you need in order to fix it.
      if (cd "$NODES_DIR" && npm install "$pkg" --omit=peer --omit=dev --no-audit --no-fund); then
        echo "[setup] Installed $pkg."
      else
        echo "[setup] WARNING: could not install $pkg; its nodes will show as unrecognised." >&2
      fi
    fi
  done
fi

# --- credentials -------------------------------------------------------------
# n8n refuses to activate a workflow whose nodes point at credentials that do
# not exist, and credentials are deliberately absent from an exported workflow
# because they hold secrets. These are recreated here from the environment,
# under the fixed ids the workflow refers to.
#
# An EMPTY key still produces a credential, and that is on purpose: existence is
# what activation checks, so the webhook registers and the pipeline runs even
# before you have every key. The node holding an empty key fails at request
# time, which both search nodes survive (onError: continueRegularOutput) and
# which the finished report then discloses.
#
# The file is written to the container's own /tmp - never to /workflows, which
# is mounted read-only from the repo - with owner-only permissions, and deleted
# as soon as it is imported, so the plaintext keys do not outlive the import.
CRED_FILE=/tmp/n8n-credentials.json
umask 077
cat > "$CRED_FILE" <<JSON
[
  {
    "id": "gemini-api",
    "name": "Gemini API",
    "type": "googlePalmApi",
    "data": {
      "host": "https://generativelanguage.googleapis.com",
      "apiKey": "${GEMINI_API_KEY:-}"
    }
  },
  {
    "id": "brave-api",
    "name": "Brave Search API",
    "type": "braveSearchApi",
    "data": {
      "apiKey": "${BRAVE_API_KEY:-}",
      "baseUrl": "https://api.search.brave.com/res/v1"
    }
  },
  {
    "id": "tavily-api",
    "name": "Tavily API",
    "type": "httpHeaderAuth",
    "data": {
      "name": "Authorization",
      "value": "Bearer ${TAVILY_API_KEY:-}"
    }
  },
  {
    "id": "callback-token",
    "name": "Backend Callback Token",
    "type": "httpHeaderAuth",
    "data": {
      "name": "X-Callback-Token",
      "value": "${N8N_CALLBACK_TOKEN:-}"
    }
  }
]
JSON

# --- bring the server up BEFORE touching the database ------------------------
# n8n encrypts stored credentials, and from 3.x the key is not simply read out
# of N8N_ENCRYPTION_KEY at use time: an *active encryption key* record has to
# exist in the database, and only a server-starting command creates it. No CLI
# subcommand does - there is no `encryption-key:init`.
#
# So on a brand-new n8n-data volume, running `import:credentials` first fails
# with "No active encryption key found", and the workflow then refuses to
# activate because the credentials its nodes name do not exist. Two symptoms,
# one cause. A reused volume hides it completely, because some earlier
# `n8n start` already wrote the record - which is exactly why this survived
# until the volume was deleted and the stack rebuilt from nothing.
#
# The fix is ordering: start the server, wait for it, then set up against a
# live instance. The community-node install above deliberately stays ahead of
# this, because n8n loads custom nodes once at startup.
#
# n8n runs in the background rather than under `exec`, so TERM has to be passed
# on by hand or `docker compose down` would wait out its full timeout.
echo "[setup] Starting n8n"
n8n start &
N8N_PID=$!
trap 'kill -TERM "$N8N_PID" 2>/dev/null' INT TERM

# /healthz is liveness and answers almost immediately - well before the
# database is migrated. /healthz/readiness is the one that waits for a
# connected, migrated database.
i=0
until wget -q -O /dev/null "$N8N_LOCAL/healthz/readiness" 2>/dev/null; do
  # Do not wait on a process that has already given up; surface its exit code.
  if ! kill -0 "$N8N_PID" 2>/dev/null; then
    echo "[setup] WARNING: n8n exited during startup; nothing was imported." >&2
    wait "$N8N_PID"
    exit $?
  fi
  i=$((i + 1))
  if [ "$i" -ge 180 ]; then
    echo "[setup] WARNING: n8n did not become ready in 180s; skipping setup." >&2
    break
  fi
  sleep 1
done
if [ "$i" -lt 180 ]; then
  echo "[setup] n8n is up after ${i}s."
fi

# Storing a credential needs the active encryption key record, and the server
# writes that during its own init - after readiness, and not announced on any
# endpoint. The precondition is therefore unobservable, so retry the operation
# that needs it rather than guessing at a signal for it. On a volume that
# already has the key the first attempt succeeds and this costs one call.
echo "[setup] Importing credentials"
k=0
CRED_OK=no
while [ "$k" -lt 12 ]; do
  if n8n import:credentials --input="$CRED_FILE"; then
    CRED_OK=yes
    break
  fi
  k=$((k + 1))
  if [ "$k" -eq 1 ]; then
    echo "[setup] Credential store not ready yet (no active encryption key); retrying."
  fi
  sleep 5
done
rm -f "$CRED_FILE"

if [ "$CRED_OK" = yes ]; then
  echo "[setup] Credentials ready: gemini-api, brave-api, tavily-api, callback-token."
else
  echo "[setup] WARNING: credential import failed after ${k} attempts; the workflow" >&2
  echo "[setup]          will not activate. Check N8N_ENCRYPTION_KEY." >&2
fi

# --- workflow ----------------------------------------------------------------
if [ -f "$WORKFLOW" ]; then
  echo "[setup] Importing $WORKFLOW"
  # The workflow carries a fixed id, so this updates in place and a restart
  # cannot create duplicates. Never fatal: a bad or half-written file should
  # still leave a reachable n8n for someone to fix it in.
  if n8n import:workflow --input="$WORKFLOW"; then
    # import:workflow always deactivates (honouring the JSON's `active` field
    # needs queue mode), so activation is a second step. Until it runs the
    # production webhook is unregistered and the backend gets
    # "The requested webhook POST competitive-analysis is not registered".
    #
    # Deactivate everything else first. Two active workflows cannot share a
    # webhook path, and n8n rejects the second with "There is a conflict with
    # one of the webhooks" - which is what happens when the n8n-data volume
    # still holds an older workflow registered on the same path. That is not
    # hypothetical: reusing a volume from a previous version of this project
    # fails exactly this way, and the message names neither workflow.
    #
    # Blunt, and correct here: this n8n instance exists to run one workflow.
    echo "[setup] Releasing any webhook held by another workflow"
    n8n unpublish:workflow --all >/dev/null 2>&1 || n8n update:workflow --all --active=false >/dev/null 2>&1 || true

    # The CLI verb for activation was renamed across n8n versions, so try the
    # current one and fall back rather than pinning the image to one release.
    echo "[setup] Activating $WORKFLOW_ID"
    if n8n publish:workflow --id="$WORKFLOW_ID" 2>/dev/null \
       || n8n update:workflow --id="$WORKFLOW_ID" --active=true; then
      # publish only records the intent - it answers "a running n8n applies this
      # change shortly" - so the webhook is not registered the instant the
      # command returns. Poll until it really answers, because this line is the
      # one a person reads as proof the stack is ready, and the backend gets
      # "the requested webhook is not registered" until it is true.
      j=0
      while [ "$j" -lt 60 ]; do
        if webhook_registered; then break; fi
        j=$((j + 1))
        sleep 1
      done
      if [ "$j" -lt 60 ]; then
        echo "[setup] Active. Webhook: POST /webhook/$WORKFLOW_ID"
      else
        echo "[setup] WARNING: $WORKFLOW_ID was published but its webhook is still" >&2
        echo "[setup]          unregistered after 60s; the backend will get a 404." >&2
      fi
    else
      echo "[setup] WARNING: activation failed; open the editor and switch it on by hand." >&2
    fi
  else
    echo "[setup] WARNING: import failed; starting n8n anyway so the UI is reachable." >&2
  fi
else
  echo "[setup] No workflow at $WORKFLOW, nothing to import." >&2
fi

# --- a note on the reconciler -------------------------------------------------
# The backend can also POLL n8n for the fate of a run, which is how it notices a
# run that died without calling back. That needs an n8n *public API* key in
# N8N_API_KEY, and the CLI cannot mint one - it is Settings -> n8n API -> Create
# an API key in the editor. Without it the reconciler still works, but it can
# only time a run out rather than report what n8n says went wrong.
if [ -z "${N8N_API_KEY:-}" ]; then
  echo "[setup] Note: N8N_API_KEY is unset, so the backend's reconciler will fall back to"
  echo "[setup]       timing out stalled runs instead of reading their real outcome."
  echo "[setup]       Create one under Settings -> n8n API to get the better behaviour."
fi

# n8n is already running - started above, because the credential import needs a
# live server. Hand the foreground back to it so the container's lifetime is
# still the server's lifetime and its exit code is still the container's.
echo "[setup] Setup complete; n8n is serving."
wait "$N8N_PID"
exit $?
