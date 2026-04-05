from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import core.database as db
import core.state_machine as sm
from core.exceptions import OrderPlacementError, RiskValidationError
from core.models import AuditEvent, Setup, SetupState, TradeSide
from engine.position_sizer import compute_position_size, compute_tp_levels
from hyperliquid.client import HyperliquidClient

logger = logging.getLogger(__name__)

# Exchange precision defaults — real values fetched from HL metadata in future
_DEFAULT_MIN_SIZE = 0.0001
_DEFAULT_INCREMENT = 0.0001


class OrderManager:
    def __init__(self, client: HyperliquidClient) -> None:
        self._client = client

    # ------------------------------------------------------------------
    # Entry
    # ------------------------------------------------------------------

    async def execute_entry(self, setup: Setup) -> Setup:
        """
        TRIGGERED → PENDING_ENTRY → FILLED → STOP_PLACED → TAKE_PROFITS_PLACED → OPEN
        If any step fails, transitions to ERROR and attempts to close the position.
        """
        setup = sm.transition(setup, SetupState.PENDING_ENTRY,
                              payload={"wick_extreme": setup.wick_extreme})

        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        entry_side = TradeSide(side_str)

        # ------ Risk validation ------
        try:
            wick = setup.wick_extreme
            if wick is None:
                raise RiskValidationError("wick_extreme is None at entry — cannot compute position size")

            # We use wick as the stop; entry is not yet known (market order)
            # Use current price as proxy to compute size; actual fill may differ slightly
            approx_entry = await self._client.get_current_price(setup.symbol)
            size = compute_position_size(
                setup.dollar_risk, approx_entry, wick,
                _DEFAULT_MIN_SIZE, _DEFAULT_INCREMENT,
            )
        except RiskValidationError as exc:
            logger.warning("Setup %s rejected by risk engine: %s", setup.id, exc)
            return sm.transition(setup, SetupState.REJECTED, payload={"reason": str(exc)})

        # ------ Place market order ------
        try:
            result = await self._client.place_market_order(
                symbol=setup.symbol,
                side=entry_side,
                size=size,
            )
        except Exception as exc:
            logger.error("Entry order failed for setup %s: %s", setup.id, exc)
            return sm.transition(
                setup, SetupState.ERROR,
                payload={"error": str(exc), "stage": "entry_order"},
            )

        if result.get("status") != "ok" or not result.get("filled_price"):
            return sm.transition(
                setup, SetupState.REJECTED,
                payload={"reason": "order_not_filled", "result": result},
            )

        fill_price = float(result["filled_price"])
        stop_price = float(setup.wick_extreme)  # type: ignore[arg-type]

        # Recompute exact size with actual fill price
        try:
            exact_size = compute_position_size(
                setup.dollar_risk, fill_price, stop_price,
                _DEFAULT_MIN_SIZE, _DEFAULT_INCREMENT,
            )
        except RiskValidationError:
            exact_size = size  # fall back to originally placed size

        # Compute TP levels
        tp = compute_tp_levels(
            side=entry_side,
            entry_price=fill_price,
            stop_price=stop_price,
            position_size=exact_size,
            size_increment=_DEFAULT_INCREMENT,
        )

        updated = setup.model_copy(update={
            "hl_order_id_entry": result["order_id"],
            "entry_price_actual": fill_price,
            "stop_price": stop_price,
            "position_size": exact_size,
            "tp1_price": tp.tp1_price,
            "tp2_price": tp.tp2_price,
            "tp3_price": tp.tp3_price,
            "tp1_size": tp.tp1_size,
            "tp2_size": tp.tp2_size,
            "tp3_size": tp.tp3_size,
        })
        db.save_setup(updated)

        setup = sm.transition(updated, SetupState.FILLED,
                              payload={"fill_price": fill_price, "size": exact_size})

        db.append_audit_event(AuditEvent(
            setup_id=setup.id,
            event_type="order_placed",
            payload={"type": "entry", "order_id": result["order_id"],
                     "fill_price": fill_price, "size": exact_size},
            source="engine",
        ))
        logger.info("Setup %s FILLED @ %.4f size=%.4f", setup.id, fill_price, exact_size)

        # ------ Place SL (must succeed before TPs) ------
        setup = await self.place_stop_loss(setup)
        if SetupState(setup.state) == SetupState.ERROR:
            return setup

        # ------ Place TPs ------
        setup = await self.place_take_profits(setup)
        return setup

    # ------------------------------------------------------------------
    # Stop loss
    # ------------------------------------------------------------------

    async def place_stop_loss(self, setup: Setup) -> Setup:
        # Idempotency
        if setup.hl_order_id_sl:
            logger.debug("SL already placed for setup %s", setup.id)
            return setup

        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        # SL is the opposite side to close the position
        sl_side = TradeSide.SHORT if side_str == "long" else TradeSide.LONG

        try:
            result = await self._client.place_stop_market_order(
                symbol=setup.symbol,
                side=sl_side,
                size=setup.position_size,
                trigger_price=setup.stop_price,
            )
        except Exception as exc:
            logger.critical("CRITICAL: SL placement failed for setup %s: %s", setup.id, exc)
            # Emergency market close
            await self._emergency_close(setup, reason=f"sl_placement_failed: {exc}")
            return sm.transition(
                setup, SetupState.ERROR,
                payload={"error": str(exc), "stage": "stop_loss"},
            )

        updated = setup.model_copy(update={"hl_order_id_sl": result["order_id"]})
        db.save_setup(updated)
        db.append_audit_event(AuditEvent(
            setup_id=setup.id,
            event_type="order_placed",
            payload={"type": "stop_loss", "order_id": result["order_id"],
                     "stop_price": setup.stop_price},
            source="engine",
        ))
        setup = sm.transition(updated, SetupState.STOP_PLACED,
                              payload={"stop_price": setup.stop_price})
        logger.info("Setup %s SL placed @ %.4f", setup.id, setup.stop_price)
        return setup

    # ------------------------------------------------------------------
    # Take profits
    # ------------------------------------------------------------------

    async def place_take_profits(self, setup: Setup) -> Setup:
        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        tp_side = TradeSide.SHORT if side_str == "long" else TradeSide.LONG

        tps = [
            ("tp1", setup.tp1_price, setup.tp1_size, "hl_order_id_tp1"),
            ("tp2", setup.tp2_price, setup.tp2_size, "hl_order_id_tp2"),
            ("tp3", setup.tp3_price, setup.tp3_size, "hl_order_id_tp3"),
        ]

        placed_ids: dict[str, str] = {}

        for label, price, size, id_field in tps:
            # Idempotency
            if getattr(setup, id_field):
                continue

            try:
                result = await self._client.place_limit_order(
                    symbol=setup.symbol,
                    side=tp_side,
                    size=size,
                    price=price,
                    reduce_only=True,
                )
                placed_ids[id_field] = result["order_id"]
                db.append_audit_event(AuditEvent(
                    setup_id=setup.id,
                    event_type="order_placed",
                    payload={"type": label, "order_id": result["order_id"],
                             "price": price, "size": size},
                    source="engine",
                ))
                logger.info("Setup %s %s placed @ %.4f size=%.4f", setup.id, label.upper(), price, size)
            except Exception as exc:
                logger.error("TP %s placement failed for setup %s: %s", label, setup.id, exc)
                # Cancel already-placed TPs and mark error
                for cancel_field, cancel_id in placed_ids.items():
                    try:
                        await self._client.cancel_order(setup.symbol, cancel_id)
                    except Exception:
                        pass
                return sm.transition(
                    setup, SetupState.ERROR,
                    payload={"error": str(exc), "stage": f"{label}_placement"},
                )

        if placed_ids:
            updated = setup.model_copy(update=placed_ids)
            db.save_setup(updated)
            setup = sm.transition(updated, SetupState.TAKE_PROFITS_PLACED)
            setup = sm.transition(setup, SetupState.OPEN)

        return setup

    # ------------------------------------------------------------------
    # Fill handlers (called when exchange reports a fill)
    # ------------------------------------------------------------------

    async def handle_tp_fill(self, setup: Setup, which_tp: int) -> Setup:
        """Called when TP1, TP2, or TP3 fill is detected."""
        tp_state_map = {1: SetupState.TP1_HIT, 2: SetupState.TP2_HIT, 3: SetupState.TP3_HIT}
        to_state = tp_state_map[which_tp]

        updated_fields: dict = {f"tp{which_tp}_hit": True}
        updated = setup.model_copy(update=updated_fields)
        db.save_setup(updated)

        setup = sm.transition(
            updated, to_state,
            payload={"tp": which_tp},
        )
        logger.info("Setup %s TP%s HIT", setup.id, which_tp)

        if which_tp == 3:
            # Position fully closed — cancel SL
            await self._cancel_sl(setup)
            realized = self._compute_realized_pnl(setup)
            final = setup.model_copy(update={"realized_pnl": realized, "closed_at": datetime.utcnow()})
            db.save_setup(final)
            setup = sm.transition(final, SetupState.STOPPED,
                                  payload={"reason": "all_tps_hit", "realized_pnl": realized})
            logger.info("Setup %s fully closed via TPs. PnL=%.2f", setup.id, realized or 0)

        return setup

    async def handle_stop_fill(self, setup: Setup) -> Setup:
        """Called when the stop loss fills."""
        # Cancel remaining TP orders
        for field_name in ("hl_order_id_tp1", "hl_order_id_tp2", "hl_order_id_tp3"):
            oid = getattr(setup, field_name)
            if oid and not getattr(setup, field_name.replace("order_id_", "").replace("hl_", "") + "_hit", False):
                try:
                    await self._client.cancel_order(setup.symbol, oid)
                except Exception:
                    pass

        realized = self._compute_realized_pnl(setup)
        updated = setup.model_copy(update={"realized_pnl": realized, "closed_at": datetime.utcnow()})
        db.save_setup(updated)
        setup = sm.transition(updated, SetupState.STOPPED,
                              payload={"reason": "stop_hit", "realized_pnl": realized})
        logger.info("Setup %s STOPPED. PnL=%.2f", setup.id, realized or 0)
        return setup

    # ------------------------------------------------------------------
    # Kill switch
    # ------------------------------------------------------------------

    async def cancel_all_orders(self, setup: Setup) -> Setup:
        """Used by manual kill switch and error recovery."""
        for field_name in ("hl_order_id_sl", "hl_order_id_tp1", "hl_order_id_tp2", "hl_order_id_tp3"):
            oid = getattr(setup, field_name)
            if oid:
                try:
                    await self._client.cancel_order(setup.symbol, oid)
                except Exception as exc:
                    logger.warning("Could not cancel order %s: %s", oid, exc)

        current_state = SetupState(setup.state)
        from core.state_machine import can_transition
        if can_transition(current_state, SetupState.CANCELLED):
            setup = sm.transition(setup, SetupState.CANCELLED,
                                  payload={"reason": "manual_kill_switch"}, source="user")
        return setup

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _emergency_close(self, setup: Setup, reason: str) -> None:
        """Best-effort market close — used when SL placement fails."""
        logger.critical("Emergency close for setup %s: %s", setup.id, reason)
        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        close_side = TradeSide.SHORT if side_str == "long" else TradeSide.LONG
        try:
            await self._client.place_market_order(
                symbol=setup.symbol,
                side=close_side,
                size=setup.position_size or 0,
                reduce_only=True,
            )
            db.append_audit_event(AuditEvent(
                setup_id=setup.id,
                event_type="system",
                payload={"action": "emergency_close", "reason": reason},
                source="engine",
            ))
        except Exception as exc:
            logger.critical("Emergency close ALSO failed for setup %s: %s", setup.id, exc)

    async def _cancel_sl(self, setup: Setup) -> None:
        if setup.hl_order_id_sl:
            try:
                await self._client.cancel_order(setup.symbol, setup.hl_order_id_sl)
            except Exception as exc:
                logger.warning("Could not cancel SL order %s: %s", setup.hl_order_id_sl, exc)

    def _compute_realized_pnl(self, setup: Setup) -> Optional[float]:
        if setup.entry_price_actual is None or setup.position_size is None:
            return None
        side_str = setup.side if isinstance(setup.side, str) else setup.side.value
        stop = setup.stop_price or 0.0
        entry = setup.entry_price_actual
        # Rough PnL: assume stopped at stop price (actual may differ for TPs)
        if side_str == "long":
            pnl_per_unit = stop - entry
        else:
            pnl_per_unit = entry - stop
        return round(pnl_per_unit * setup.position_size, 4)
