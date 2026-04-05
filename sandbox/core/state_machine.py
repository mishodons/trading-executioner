from __future__ import annotations

from datetime import datetime
from typing import Optional

from core.exceptions import InvalidTransitionError
from core.models import AuditEvent, Setup, SetupState
import core.database as db

# ---------------------------------------------------------------------------
# Allowed transitions
# ---------------------------------------------------------------------------

TRANSITIONS: dict[SetupState, set[SetupState]] = {
    SetupState.DRAFT: {
        SetupState.ARMED,
        SetupState.CANCELLED,
    },
    SetupState.ARMED: {
        SetupState.CROSSED,
        SetupState.CANCELLED,
        SetupState.EXPIRED,
    },
    SetupState.CROSSED: {
        SetupState.WAITING_FOR_REENTRY,
        SetupState.CANCELLED,
        SetupState.EXPIRED,
        SetupState.ERROR,
    },
    SetupState.WAITING_FOR_REENTRY: {
        SetupState.TRIGGERED,
        SetupState.CANCELLED,
        SetupState.EXPIRED,
        SetupState.ERROR,
    },
    SetupState.TRIGGERED: {
        SetupState.PENDING_ENTRY,
        SetupState.CANCELLED,
        SetupState.ERROR,
    },
    SetupState.PENDING_ENTRY: {
        SetupState.FILLED,
        SetupState.PARTIALLY_FILLED,
        SetupState.REJECTED,
        SetupState.ERROR,
    },
    SetupState.FILLED: {
        SetupState.STOP_PLACED,
        SetupState.ERROR,
    },
    SetupState.PARTIALLY_FILLED: {
        SetupState.FILLED,
        SetupState.STOP_PLACED,
        SetupState.ERROR,
    },
    SetupState.STOP_PLACED: {
        SetupState.TAKE_PROFITS_PLACED,
        SetupState.STOPPED,
        SetupState.ERROR,
    },
    SetupState.TAKE_PROFITS_PLACED: {
        SetupState.OPEN,
        SetupState.ERROR,
    },
    SetupState.OPEN: {
        SetupState.TP1_HIT,
        SetupState.STOPPED,
        SetupState.CANCELLED,
        SetupState.ERROR,
    },
    SetupState.TP1_HIT: {
        SetupState.TP2_HIT,
        SetupState.STOPPED,
        SetupState.ERROR,
    },
    SetupState.TP2_HIT: {
        SetupState.TP3_HIT,
        SetupState.STOPPED,
        SetupState.ERROR,
    },
    SetupState.TP3_HIT: {
        SetupState.STOPPED,
        SetupState.ERROR,
    },
    # Terminal states — no outbound transitions
    SetupState.STOPPED: set(),
    SetupState.CANCELLED: set(),
    SetupState.EXPIRED: set(),
    SetupState.REJECTED: set(),
    SetupState.ERROR: set(),
}


def can_transition(from_state: SetupState, to_state: SetupState) -> bool:
    allowed = TRANSITIONS.get(SetupState(from_state), set())
    return SetupState(to_state) in allowed


def transition(
    setup: Setup,
    to_state: SetupState,
    payload: Optional[dict] = None,
    source: str = "engine",
) -> Setup:
    """
    Validate and apply a state transition.

    - Validates the transition is in the TRANSITIONS map.
    - Updates setup.state and setup.updated_at.
    - Atomically writes the setup row + audit log entry to SQLite.
    - Returns the updated Setup instance.

    Raises InvalidTransitionError if the transition is not allowed.
    """
    from_state = SetupState(setup.state)
    to_state = SetupState(to_state)

    allowed = TRANSITIONS.get(from_state, set())
    if to_state not in allowed:
        raise InvalidTransitionError(from_state.value, to_state.value)

    now = datetime.utcnow()
    updated = setup.model_copy(update={"state": to_state.value, "updated_at": now})

    # Set convenience timestamps
    if to_state == SetupState.ARMED:
        updated = updated.model_copy(update={"armed_at": now})
    elif to_state == SetupState.TRIGGERED:
        updated = updated.model_copy(update={"triggered_at": now})
    elif to_state == SetupState.FILLED:
        updated = updated.model_copy(update={"filled_at": now})
    elif to_state in (
        SetupState.STOPPED,
        SetupState.TP3_HIT,
        SetupState.CANCELLED,
        SetupState.EXPIRED,
        SetupState.REJECTED,
        SetupState.ERROR,
    ):
        updated = updated.model_copy(update={"closed_at": now})

    event = AuditEvent(
        timestamp=now,
        setup_id=setup.id,
        event_type="state_transition",
        from_state=from_state.value,
        to_state=to_state.value,
        payload=payload,
        source=source,
    )

    db.save_setup_and_audit(updated, event)
    return updated
