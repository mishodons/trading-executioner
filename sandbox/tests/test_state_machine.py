import pytest
import os
import tempfile

from core.exceptions import InvalidTransitionError
from core.models import Setup, SetupState, TradeSide
from core import state_machine as sm


def make_setup(state: SetupState = SetupState.DRAFT) -> Setup:
    return Setup(
        symbol="ETH",
        side=TradeSide.SHORT,
        liquidity_level=3000.0,
        dollar_risk=100.0,
        state=state,
    )


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """Point database at a fresh temp file for each test."""
    db_path = str(tmp_path / "test.db")
    monkeypatch.setenv("DATABASE_PATH", db_path)
    # Reload config + db modules with fresh settings
    import importlib
    import core.config as cfg_mod
    import core.database as db_mod

    # Patch settings directly
    cfg_mod.settings.database_path = db_path

    # Reset DB connection
    db_mod._conn = None
    db_mod.initialize_db()
    yield
    db_mod._conn = None


class TestValidTransitions:
    def test_draft_to_armed(self):
        setup = make_setup(SetupState.DRAFT)
        import core.database as db_mod
        db_mod.save_setup(setup)
        result = sm.transition(setup, SetupState.ARMED)
        assert result.state == SetupState.ARMED.value

    def test_armed_sets_armed_at(self):
        setup = make_setup(SetupState.DRAFT)
        import core.database as db_mod
        db_mod.save_setup(setup)
        result = sm.transition(setup, SetupState.ARMED)
        assert result.armed_at is not None

    def test_full_happy_path(self):
        import core.database as db_mod
        setup = make_setup(SetupState.DRAFT)
        db_mod.save_setup(setup)

        path = [
            SetupState.ARMED,
            SetupState.CROSSED,
            SetupState.WAITING_FOR_REENTRY,
            SetupState.TRIGGERED,
            SetupState.PENDING_ENTRY,
            SetupState.FILLED,
            SetupState.STOP_PLACED,
            SetupState.TAKE_PROFITS_PLACED,
            SetupState.OPEN,
            SetupState.TP1_HIT,
            SetupState.TP2_HIT,
            SetupState.TP3_HIT,
            SetupState.STOPPED,
        ]
        for state in path:
            setup = sm.transition(setup, state)
            assert setup.state == state.value

    def test_armed_to_cancelled(self):
        import core.database as db_mod
        setup = make_setup(SetupState.DRAFT)
        db_mod.save_setup(setup)
        setup = sm.transition(setup, SetupState.ARMED)
        result = sm.transition(setup, SetupState.CANCELLED)
        assert result.state == SetupState.CANCELLED.value

    def test_armed_to_expired(self):
        import core.database as db_mod
        setup = make_setup(SetupState.DRAFT)
        db_mod.save_setup(setup)
        setup = sm.transition(setup, SetupState.ARMED)
        result = sm.transition(setup, SetupState.EXPIRED)
        assert result.state == SetupState.EXPIRED.value

    def test_open_to_stopped(self):
        import core.database as db_mod
        setup = make_setup(SetupState.OPEN)
        db_mod.save_setup(setup)
        result = sm.transition(setup, SetupState.STOPPED)
        assert result.closed_at is not None


class TestInvalidTransitions:
    def test_draft_cannot_go_to_open(self):
        import core.database as db_mod
        setup = make_setup(SetupState.DRAFT)
        db_mod.save_setup(setup)
        with pytest.raises(InvalidTransitionError):
            sm.transition(setup, SetupState.OPEN)

    def test_terminal_state_has_no_transitions(self):
        import core.database as db_mod
        for terminal in (
            SetupState.STOPPED, SetupState.CANCELLED,
            SetupState.EXPIRED, SetupState.REJECTED, SetupState.ERROR,
        ):
            setup = make_setup(terminal)
            db_mod.save_setup(setup)
            with pytest.raises(InvalidTransitionError):
                sm.transition(setup, SetupState.ARMED)

    def test_cannot_go_backwards(self):
        import core.database as db_mod
        setup = make_setup(SetupState.OPEN)
        db_mod.save_setup(setup)
        with pytest.raises(InvalidTransitionError):
            sm.transition(setup, SetupState.ARMED)

    def test_can_transition_predicate(self):
        assert sm.can_transition(SetupState.DRAFT, SetupState.ARMED) is True
        assert sm.can_transition(SetupState.DRAFT, SetupState.OPEN) is False
        assert sm.can_transition(SetupState.STOPPED, SetupState.ARMED) is False


class TestAuditLog:
    def test_transition_writes_audit_event(self):
        import core.database as db_mod
        setup = make_setup(SetupState.DRAFT)
        db_mod.save_setup(setup)
        sm.transition(setup, SetupState.ARMED, payload={"test": True})
        events = db_mod.load_audit_log(setup_id=setup.id)
        assert any(
            e.from_state == "draft" and e.to_state == "armed"
            for e in events
        )
