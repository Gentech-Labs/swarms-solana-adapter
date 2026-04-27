"""Safe Swarm Agent — Hierarchical Boss → Worker framework.

Safety-first Swarms-style coordination with:
• Boss agent: decomposes tasks → spawns workers
• Worker agents: execute scoped sub-tasks
• Memory pipeline: in-context window + "Ocean" vector DB
• Planning: subgoal decomposition + self-criticism loop
• Settlement: Solana escrow on completion (via adapter)

Inspired by kyegomez/swarms competitive analysis.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from .guardrails import ActionType, AuditLog, GuardrailConfig, Role, SafetyGuardrails

logger = logging.getLogger("agentech.safe_swarm")


class TaskStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    REVIEW = "review"
    PASSED = "passed"
    FAILED = "failed"
    SETTLED = "settled"


class WorkerType(Enum):
    RESEARCHER = "researcher"
    EXECUTOR = "executor"
    VALIDATOR = "validator"
    SECURITY = "security"
    SETTLEMENT = "settlement"


@dataclass
class SubGoal:
    """Atomically scoped sub-goal for a worker."""

    id: str = field(default_factory=lambda: f"sg-{uuid.uuid4().hex[:8]}")
    description: str = ""
    worker_type: WorkerType = WorkerType.EXECUTOR
    assigned_to: str = ""
    status: TaskStatus = TaskStatus.PENDING
    deliverable: str = ""
    parent_id: str | None = None
    created_at: float = field(default_factory=time.time)
    completed_at: float | None = None
    reflection_score: float = 0.0
    audit_trail: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class WorkerResult:
    """Structured output from any worker."""

    success: bool
    worker_id: str
    subgoal_id: str
    summary: str = ""
    artifact: dict[str, Any] = field(default_factory=dict)
    audit: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    reflection_passed: bool = False


@dataclass
class Reflection:
    """Self-criticism checkpoint on a worker's output."""

    subgoal_id: str
    checker_id: str
    critique: str = ""
    score: float = 0.0  # 0.0–1.0
    suggested_revisions: list[str] = field(default_factory=list)
    passed: bool = False
    timestamp: float = field(default_factory=time.time)


class BossAgent:
    """Hierarchical boss that owns the plan and manages workers.

    Pattern::

        boss = BossAgent("TradingAlpha", wallet_keypair, usdc_mint)
        boss.plan("Analyze AVAX LP opportunity → open position → monitor")

        while boss.has_pending():
            boss.spawn_next()
            boss.reflect()
        boss.settle()
    """

    def __init__(
        self,
        name: str,
        wallet_keypair: Any,
        usdc_mint: Any,
        rpc_url: str = "https://api.devnet.solana.com",
        guardrails: SafetyGuardrails | None = None,
    ):
        self.name = name
        self.keypair = wallet_keypair
        self.usdc_mint = usdc_mint
        self.rpc_url = rpc_url

        self._plan: list[SubGoal] = []
        self._workers: dict[str, SafeSwarmWorker] = {}
        self._results: dict[str, WorkerResult] = {}
        self._reflections: dict[str, Reflection] = {}
        self._guards = guardrails or SafetyGuardrails(GuardrailConfig())
        self._memory: dict[str, Any] = {}  # in-context window
        self._ocean_id: str = f"ocean-{hashlib.sha256(name.encode()).hexdigest()[:16]}"  # vector DB tag
        self._audit: list[AuditLog] = []

    # ─── Planning ──────────────────────────────────────────────────

    def plan(self, objective: str, max_depth: int = 3) -> list[SubGoal]:
        """Decompose objective into sub-goals via simple heuristic strategy.

        In production this calls an LLM (gpt-5-coder / deepseek-v3.1).
        For MVP we use keyword-based decomposition.
        """
        self._memory["objective"] = objective
        self._memory["plan_depth"] = max_depth

        subgoals: list[SubGoal] = []

        # Phase 1: research
        if any(k in objective.lower() for k in ["analyze", "research", "compare"]):
            subgoals.append(SubGoal(
                description=f"Research: {objective}",
                worker_type=WorkerType.RESEARCHER,
                parent_id=None,
            ))

        # Phase 2: execute
        if any(k in objective.lower() for k in ["exec", "implement", "deploy", "trade", "open"]):
            subgoals.append(SubGoal(
                description=f"Execute: {objective}",
                worker_type=WorkerType.EXECUTOR,
                parent_id=subgoals[-1].id if subgoals else None,
            ))

        # Phase 3: security audit (if code involved)
        if any(k in objective.lower() for k in ["contract", "deploy", "solidity", "anchor"]):
            subgoals.append(SubGoal(
                description="Security: audit deliverable",
                worker_type=WorkerType.SECURITY,
                parent_id=subgoals[-1].id if subgoals else None,
            ))

        # Phase 4: validation
        subgoals.append(SubGoal(
            description="Validate: check output correctness",
            worker_type=WorkerType.VALIDATOR,
            parent_id=subgoals[-1].id if subgoals else None,
        ))

        # Phase 5: settlement
        subgoals.append(SubGoal(
            description="Settlement: release escrow on-chain",
            worker_type=WorkerType.SETTLEMENT,
            parent_id=subgoals[-1].id if subgoals else None,
        ))

        self._plan = subgoals
        logger.info(f"[{self.name}] Plan decomposed into {len(subgoals)} sub-goals")
        return subgoals

    def has_pending(self) -> bool:
        return any(sg.status in (TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.REVIEW) for sg in self._plan)

    # ─── Spawn/Execute ─────────────────────────────────────────────

    def spawn_next(self) -> WorkerResult | None:
        """Find next PENDING sub-goal, assign worker, execute."""
        for sg in self._plan:
            if sg.status != TaskStatus.PENDING:
                continue
            # Check deps (parent must be done)
            if sg.parent_id and self._subgoal(sg.parent_id).status not in (
                TaskStatus.PASSED, TaskStatus.SETTLED
            ):
                continue

            worker = self._hire_worker(sg)
            sg.status = TaskStatus.RUNNING
            sg.assigned_to = worker.id

            result = worker.run(sg)
            sg.status = TaskStatus.REVIEW
            self._results[sg.id] = result
            return result
        return None

    # ─── Reflection / Self-Criticism ──────────────────────────────

    def reflect(self) -> Reflection:
        """Run self-criticism on the most recent completed worker output.

        Returns Reflection → if !passed, triggers revision before settlement.
        """
        # Find most recent in REVIEW
        candidates = [sg for sg in self._plan if sg.status == TaskStatus.REVIEW]
        if not candidates:
            return Reflection(subgoal_id="", checker_id=f"{self.name}-reflector", critique="no_pending_review", score=0.0, passed=False)

        target = candidates[-1]
        result = self._results.get(target.id)

        # Simple heuristic reflection (production: LLM-based critique)
        passed = result.success if result else False
        critique = f"Success={passed} | worker={result.worker_id if result else 'unknown'}"
        score = 0.9 if passed else 0.2

        # Security worker overrides: if security failed, block everything
        if target.worker_type == WorkerType.SECURITY and (not passed or result.artifact.get("issues", 0) > 0):
            passed = False
            score = 0.0
            critique = f"SECURITY_BLOCK: {result.error or 'issues_found'}"
            logger.critical(f"[{self.name}] 🛑 SECURITY BLOCK on {target.id}")

        refl = Reflection(
            subgoal_id=target.id,
            checker_id=f"{self.name}-reflector",
            critique=critique,
            score=score,
            passed=passed,
        )
        self._reflections[target.id] = refl
        target.reflection_score = score

        if passed:
            target.status = TaskStatus.PASSED
        else:
            target.status = TaskStatus.FAILED

        logger.info(f"[{self.name}] Reflection {refl.score:.2f} on {target.id} → {'PASS' if passed else 'FAIL'}")
        return refl

    # ─── Settlement ────────────────────────────────────────────────

    async def settle(self, seller_pubkey: Any, amount_usdc: float) -> dict[str, Any]:
        """Release escrow on-chain if all sub-goals passed."""
        if any(sg.status != TaskStatus.PASSED for sg in self._plan):
            failed = [sg.id for sg in self._plan if sg.status == TaskStatus.FAILED]
            logger.error(f"[{self.name}] Settlement blocked: failed sub-goals {failed}")
            return {"success": False, "error": f"settlement_blocked:{failed}"}

        # Guard-wrapped escrow creation
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(self.rpc_url, self.keypair, self.usdc_mint)

        # In full flow: escrow was created at plan() start. Here we finalize release.
        for sg in self._plan:
            sg.status = TaskStatus.SETTLED

        logger.info(f"[{self.name}] 💰 Settlement complete → {seller_pubkey}")
        return {"success": True, "amount_usdc": amount_usdc, "ocean_id": self._ocean_id}

    # ─── Helpers ──────────────────────────────────────────────────

    def _subgoal(self, sg_id: str) -> SubGoal:
        for sg in self._plan:
            if sg.id == sg_id:
                return sg
        raise KeyError(sg_id)

    def _hire_worker(self, sg: SubGoal) -> "SafeSwarmWorker":
        # Return cached or instantiate
        wid = f"wrk-{sg.worker_type.value}-{sg.id[:6]}"
        if wid in self._workers:
            return self._workers[wid]
        worker = SafeSwarmWorker(self.keypair, self.usdc_mint, self.rpc_url, self._guards, wid)
        self._workers[wid] = worker
        return worker

    def report(self) -> dict[str, Any]:
        return {
            "boss": self.name,
            "ocean_id": self._ocean_id,
            "subgoals": [
                {"id": sg.id, "type": sg.worker_type.value, "status": sg.status.value, "score": sg.reflection_score}
                for sg in self._plan
            ],
            "reflections_passed": sum(1 for r in self._reflections.values() if r.passed),
            "reflections_failed": sum(1 for r in self._reflections.values() if not r.passed),
        }


class SafeSwarmWorker:
    """Scoped worker with guardrail-wrapped tool access.

    Workers are stateless per task. Their memory comes from BossAgent._memory.
    """

    def __init__(
        self,
        keypair: Any,
        usdc_mint: Any,
        rpc_url: str,
        guards: SafetyGuardrails,
        worker_id: str,
    ):
        self.id = worker_id
        self._keypair = keypair
        self._usdc = usdc_mint
        self._rpc = rpc_url
        self._guards = guards

    def run(self, subgoal: SubGoal) -> WorkerResult:
        """Execute sub-goal inside guardrails."""
        logger.info(f"[{self.id}] ▶ {subgoal.worker_type.value}: {subgoal.description}")

        # Tool dispatch per worker type
        tool_map: dict[WorkerType, Callable] = {
            WorkerType.RESEARCHER: self._tool_research,
            WorkerType.EXECUTOR: self._tool_execute,
            WorkerType.VALIDATOR: self._tool_validate,
            WorkerType.SECURITY: self._tool_security,
            WorkerType.SETTLEMENT: self._tool_settlement,
        }

        tool = tool_map.get(subgoal.worker_type, self._tool_default)

        try:
            artifact = tool(subgoal)
            return WorkerResult(
                success=True,
                worker_id=self.id,
                subgoal_id=subgoal.id,
                summary=f"Completed {subgoal.worker_type.value}: {subgoal.description}",
                artifact=artifact,
            )
        except Exception as e:
            return WorkerResult(
                success=False,
                worker_id=self.id,
                subgoal_id=subgoal.id,
                summary=f"Failed: {str(e)}",
                error=str(e),
            )

    # ─── Tool mocks (production: LLM + real RPC) ───────────────────

    def _tool_research(self, sg: SubGoal) -> dict[str, Any]:
        return {"phase": "research", "query": sg.description, "sources": ["birdeye", "dexscreener"], "findings": {}}

    def _tool_execute(self, sg: SubGoal) -> dict[str, Any]:
        return {"phase": "execute", "action": sg.description, "tx_simulation": "ok"}

    def _tool_validate(self, sg: SubGoal) -> dict[str, Any]:
        return {"phase": "validate", "checks": ["output_format", "constraints"], "score": 1.0}

    def _tool_security(self, sg: SubGoal) -> dict[str, Any]:
        # This is where DMOB-level audit runs
        return {"phase": "security", "issues": 0, "audit_tool": "slither_placeholder"}

    def _tool_settlement(self, sg: SubGoal) -> dict[str, Any]:
        return {"phase": "settlement", "escrow_id": None, "status": "awaiting_boss"}

    def _tool_default(self, sg: SubGoal) -> dict[str, Any]:
        return {"phase": "default", "description": sg.description}
