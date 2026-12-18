from __future__ import annotations

from comparisons.enums import RunStatus
from foundation.machines import StateMachine


class RunStateMachine(StateMachine):
    """Legal moves for a comparison run.

    `queued -> completed` looks wrong and is not. The dispatcher POSTs to n8n and
    then writes `running`; on loopback the whole workflow can finish and call
    back before that write lands. Allowing the jump is what stops a finished run
    being dragged backwards into `running` and then timing out.

    `completed` is terminal: a delivered dossier is never re-opened. A failed run
    goes back through `queued` rather than straight to `running`, so a retry is
    always a fresh dispatch with the same guards as the first.
    """

    transitions = {
        RunStatus.QUEUED: {RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.FAILED},
        RunStatus.RUNNING: {RunStatus.COMPLETED, RunStatus.FAILED},
        RunStatus.COMPLETED: set(),
        RunStatus.FAILED: {RunStatus.QUEUED},
    }
