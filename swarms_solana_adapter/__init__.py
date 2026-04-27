"""Agentech-Solana: Swarms-native bridge to AgentEscrow on Solana.

One-line setup for AI agents to escrow, validate, and release
USDC payments on-chain.
"""

__version__ = "0.1.0"
__all__ = [
    "AgentEscrowClient",
    "SwarmsEscrowAdapter",
    "SwarmsTool",
    "EscrowResult",
    "derive_escrow_pda",
    "derive_vault_pda",
    "derive_config_pda",
    "SafetyGuardrails",
    "GuardrailConfig",
    "BossAgent",
    "SafeSwarmWorker",
    "WorkerResult",
]

from .accounts import derive_config_pda, derive_escrow_pda, derive_vault_pda
from .client import AgentEscrowClient
from .guardrails import GuardrailConfig, SafetyGuardrails
from .safe_swarm import BossAgent, SafeSwarmWorker, WorkerResult
from .swarms_shim import EscrowResult, SwarmsEscrowAdapter
from .swarms_tool import SwarmsTool
