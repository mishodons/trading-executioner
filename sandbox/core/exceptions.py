class TradingExecutionerError(Exception):
    """Base exception for all Trading Executioner errors."""


class ConfigurationError(TradingExecutionerError):
    """Invalid or missing configuration."""


class StateMachineError(TradingExecutionerError):
    """Base for state machine errors."""


class InvalidTransitionError(StateMachineError):
    def __init__(self, from_state: str, to_state: str):
        self.from_state = from_state
        self.to_state = to_state
        super().__init__(f"Invalid transition: {from_state} → {to_state}")


class OrderError(TradingExecutionerError):
    """Base for order management errors."""


class OrderPlacementError(OrderError):
    def __init__(self, order_type: str, reason: str):
        self.order_type = order_type
        self.reason = reason
        super().__init__(f"Failed to place {order_type} order: {reason}")


class OrderCancellationError(OrderError):
    """Failed to cancel an order."""


class FeedError(TradingExecutionerError):
    """Base for price feed errors."""


class WebSocketDisconnectedError(FeedError):
    """WebSocket connection lost."""


class FeedTimeoutError(FeedError):
    """No messages received within timeout window."""


class ReconciliationError(TradingExecutionerError):
    """Startup reconciliation failed."""


class RiskValidationError(TradingExecutionerError):
    """Trade rejected due to risk rule violation."""
