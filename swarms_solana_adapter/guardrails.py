"""Safety guardrails for Swarms ↔ Solana adapter.

Enforces:
- Rate limiting per tool
- Amount caps on escrow creation
- Role-based access control (who can validate/refund)
- Structured audit logging (every on-chain action captured)
- Circuit breaker on RPC failures
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

logger = logging.getLogger("agentech.guardrails")


class ActionType(Enum):
    CREATE = "escrow_create"
    VALIDATE = "escrow_validate"
    RELEASE = "escrow_release"
    REFUND = "escrow_refund"
    READ = "escrow_read"
    BALANCE = "balance_check"


class Role(Enum):
    BUYER = "buyer"
    SELLER = "seller"
    VALIDATOR = "validator"
    ADMIN = "admin"
    OBSERVER = "observer"


@dataclass
class AuditLog:
    """Immutable audit record for every guarded action."""

    timestamp: float
    action: ActionType
    agent_id: str
    role: Role
    params: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    error: str | None = None
    tx_signature: str | None = None
    allowed: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ts": self.timestamp,
            "action": self.action.value,
            "agent": self.agent_id,
            "role": self.role.value,
            "params": self.params,
            "result": self.result,
            "error": self.error,
            "tx_sig": self.tx_signature,
            "allowed": self.allowed,
            "reason": self.reason,
        }


@dataclass
class GuardrailConfig:
    max_escrow_usdc: float = 10_000.0
    max_escrows_per_minute: int = 10
    max_validations_per_minute: int = 60
    max_refund_usdc: float = 1_000.0
    require_validator_for_release: bool = True
    rpc_circuit_breaker_threshold: int = 5
    rpc_circuit_breaker_duration: int = 30


class SafetyGuardrails:
    """Wraps any async callable with pre-checks + audit logging.

    Usage::

        guard = SafetyGuardrails(config=GuardrailConfig())

        safe_create = guard.wrap(
            ActionType.CREATE,
            Role.BUYER,
            agent_id="BossAgent-Alpha",
            raw_func=adapter.create_job_escrow,
        )

        result = await safe_create(seller=pk, amount_usdc=5_000_000)
    """

    def __init__(self, config: GuardrailConfig | None = None):
        self.cfg = config or GuardrailConfig()
        self._audit: list[AuditLog] = []
        self._windows: dict[ActionType, list[float]] = {}
        self._rpc_failures = 0
        self._circuit_open_until = 0.0

    # ─── Public API ────────────────────────────────────────────────

    def wrap(
        self,
        action: ActionType,
        role: Role,
        agent_id: str,
        raw_func: Callable[..., Any],
    ) -> Callable[..., Any]:
        """Decorate an async function with guardrails."""

        async def _guarded(*args, **kwargs):
            params = {"args": str(args), "kwargs": dict(kwargs)}
            log = AuditLog(
                timestamp=time.time(),
                action=action,
                agent_id=agent_id,
                role=role,
                params=params,
            )

            # 1. Rate-limit check
            if not self._check_rate_limit(action):
                log.allowed = False
                log.reason = "rate_limit_exceeded"
                self._audit.append(log)
                logger.warning(f"[{agent_id}] Rate limit: {action.value}")
                return {"success": False, "error": "rate_limit_exceeded", "audit": log.to_dict()}

            # 2. Amount caps on CREATE
            if action == ActionType.CREATE:
                kw = dict(kwargs)
                if args:
                    kw.setdefault("amount_usdc", args[1] if len(args) > 1 else args[0])
                amount = kw.get("amount_usdc", 0)
                # Handle raw base units vs decimal
                effective = amount / 1_000_000 if amount > 1_000 else amount
                if effective > self.cfg.max_escrow_usdc:
                    log.allowed = False
                    log.reason = f"amount_cap_exceeded:{effective}>{self.cfg.max_escrow_usdc}"
                    self._audit.append(log)
                    logger.warning(f"[{agent_id}] Amount cap: ${effective}")
                    return {"success": False, "error": log.reason, "audit": log.to_dict()}

            # 3. Role-based access
            if not self._check_role(action, role):
                log.allowed = False
                log.reason = f"role_denied:{role.value}->{action.value}"
                self._audit.append(log)
                logger.warning(f"[{agent_id}] Role denied: {role.value} for {action.value}")
                return {"success": False, "error": log.reason, "audit": log.to_dict()}

            # 4. Circuit breaker
            if time.time() < self._circuit_open_until:
                log.allowed = False
                log.reason = "circuit_breaker_open"
                self._audit.append(log)
                return {"success": False, "error": "circuit_breaker_open", "audit": log.to_dict()}

            # Guardrails passed → execute
            log.allowed = True
            try:
                result = await raw_func(*args, **kwargs)
                log.result = {"type": str(type(result).__name__)}
                if isinstance(result, dict):
                    log.tx_signature = result.get("tx_signature")
                    log.result = result
                self._rpc_failures = 0
            except Exception as e:
                log.error = str(e)
                self._rpc_failures += 1
                if self._rpc_failures >= self.cfg.rpc_circuit_breaker_threshold:
                    self._circuit_open_until = time.time() + self.cfg.rpc_circuit_breaker_duration
                    logger.error(f"[{agent_id}] Circuit breaker OPEN ({self._rpc_failures} failures)")
                raise
            finally:
                log.timestamp = time.time()
                self._audit.append(log)

            return {
                **(log.result if log.result else {}),
                "audit": log.to_dict(),
                "guarded": True,
            }

        return _guarded

    def audit_trail(self, agent_id: str | None = None) -> list[dict[str, Any]]:
        """Return all audit logs, optionally filtered by agent."""
        logs = self._audit
        if agent_id:
            logs = [l for l in logs if l.agent_id == agent_id]
        return [l.to_dict() for l in logs]

    def last_n(self, n: int = 10) -> list[dict[str, Any]]:
        return [l.to_dict() for l in self._audit[-n:]]

    # ─── Internal checks ───────────────────────────────────────────

    def _check_rate_limit(self, action: ActionType) -> bool:
        now = time.time()
        window = self._windows.setdefault(action, [])
        # Clean old entries (>60s)
        cutoff = now - 60
        self._windows[action] = [t for t in window if t > cutoff]

        limits = {
            ActionType.CREATE: self.cfg.max_escrows_per_minute,
            ActionType.VALIDATE: self.cfg.max_validations_per_minute,
        }
        return len(self._windows[action]) < limits.get(action, 100)

    @staticmethod
    def _check_role(action: ActionType, role: Role) -> bool:
        """ACL matrix."""
        rules: dict[ActionType, set[Role]] = {
            ActionType.CREATE: {Role.BUYER, Role.ADMIN},
            ActionType.VALIDATE: {Role.VALIDATOR, Role.ADMIN},
            ActionType.RELEASE: {Role.ADMIN},
            ActionType.REFUND: {Role.ADMIN},
            ActionType.READ: {Role.BUYER, Role.SELLER, Role.VALIDATOR, Role.ADMIN, Role.OBSERVER},
            ActionType.BALANCE: {Role.BUYER, Role.ADMIN, Role.OBSERVER},
        }
        return role in rules.get(action, set())

    def reset(self):
        self._audit.clear()
        self._windows.clear()
        self._rpc_failures = 0
        self._circuit_open_until = 0.0
