"""Swarms-compatible adapter shim.

Drop-in replacement for token / payment operations inside a Swarms agent.
Follows the Swarms agent contract pattern: agents declare tools,
the adapter exposes decorated callables.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from solders.keypair import Keypair
from solders.pubkey import Pubkey

from .client import AgentEscrowClient


@dataclass
class EscrowResult:
    """Structured result for agent observability."""

    success: bool
    escrow_id: int | None = None
    tx_signature: str | None = None
    error: str | None = None

    def __bool__(self) -> bool:
        return self.success


class SwarmsEscrowAdapter:
    """High-level adapter for Swarms agents.

    Wraps ``AgentEscrowClient`` with agent-friendly ergonomics:
    - one-liner create_job_escrow
    - auto-derive vault / token accounts
    - structured ``EscrowResult`` for downstream agents

    Example::

        adapter = SwarmsEscrowAdapter(
            rpc_url="https://api.devnet.solana.com",
            keypair=agent_keypair,
            usdc_mint=Pubkey.from_string("EPjFW..."),  # devnet USDC
        )

        result = await adapter.create_job_escrow(
            seller=worker_pubkey,
            amount_usdc=5_000_000,  # $5.00
        )
        if result:
            await adapter.validate_job(result.escrow_id)
            await adapter.release_payment(result.escrow_id, seller_token)
    """

    def __init__(
        self,
        rpc_url: str,
        keypair: Keypair,
        usdc_mint: Pubkey,
    ):
        self.client = AgentEscrowClient(rpc_url, keypair)
        self.usdc_mint = usdc_mint

    async def create_job_escrow(
        self,
        seller: Pubkey,
        amount_usdc: int,
    ) -> EscrowResult:
        """Create a USDC escrow for a job payment.

        Args:
            seller: Pubkey of the worker/agent receiving payment.
            amount_usdc: Amount in USDC base units (6 decimals).
        """
        try:
            escrow_id = await self.client.create_escrow(
                seller=seller,
                amount=amount_usdc,
                usdc_mint=self.usdc_mint,
            )
            return EscrowResult(
                success=True,
                escrow_id=escrow_id,
                tx_signature=None,  # TODO: capture from RPC
            )
        except Exception as e:
            return EscrowResult(success=False, error=str(e))

    async def validate_job(self, escrow_id: int) -> EscrowResult:
        """Validator submits on-chain approval."""
        try:
            sig = await self.client.validate_work(escrow_id)
            return EscrowResult(success=True, escrow_id=escrow_id, tx_signature=sig)
        except Exception as e:
            return EscrowResult(success=False, escrow_id=escrow_id, error=str(e))

    async def release_payment(
        self,
        escrow_id: int,
        seller_token: Pubkey,
    ) -> EscrowResult:
        """Release escrowed USDC to seller."""
        try:
            sig = await self.client.release_funds(escrow_id, seller_token)
            return EscrowResult(success=True, escrow_id=escrow_id, tx_signature=sig)
        except Exception as e:
            return EscrowResult(success=False, escrow_id=escrow_id, error=str(e))

    async def refund_job(
        self,
        escrow_id: int,
        buyer_token: Pubkey,
    ) -> EscrowResult:
        """Refund escrowed USDC to buyer (admin-gated)."""
        try:
            sig = await self.client.refund_buyer(escrow_id, buyer_token)
            return EscrowResult(success=True, escrow_id=escrow_id, tx_signature=sig)
        except Exception as e:
            return EscrowResult(success=False, escrow_id=escrow_id, error=str(e))

    async def get_status(self, escrow_id: int) -> dict | None:
        """Human-readable escrow status."""
        escrow = await self.client.get_escrow(escrow_id)
        if escrow is None:
            return None
        return {
            "id": escrow_id,
            "buyer": str(escrow.buyer),
            "seller": str(escrow.seller),
            "amount": escrow.amount,
            "status": str(escrow.status),
            "validated": escrow.validated,
            "created_at": escrow.created_at,
            "vault": str(escrow.vault),
        }

    async def close(self):
        await self.client.close()
