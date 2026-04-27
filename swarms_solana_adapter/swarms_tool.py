"""Swarms @tool decorators for agent auto-registration.

When a Swarms agent is instantiated with tools= kit.tools(), these
callables become available as natural-language actions.

Example::

    from swarms import Agent
    from swarms_solana_adapter import SwarmsTool

    kit = SwarmsTool(rpc_url="https://api.devnet.solana.com",
                     keypair=kp,
                     usdc_mint=usdc_mint)

    agent = Agent(
        name="SolanaEscrowAgent",
        tools=kit.tools(),
        system_prompt="You handle USDC escrows on Solana.",
    )

    agent.run("Create a 5 USDC escrow for seller XYZ.")
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from solders.keypair import Keypair
from solders.pubkey import Pubkey

from .client import AgentEscrowClient
from .swarms_shim import EscrowResult


@dataclass
class _BoundTool:
    name: str
    description: str
    func: Callable[..., Any]


class SwarmsTool:
    """Tool collection compatible with Swarms Agent toolkit interface.

    Each method is wrapped as a Swarms @tool with a descriptive prompt
    so the LLM knows when to invoke it.
    """

    def __init__(
        self,
        rpc_url: str,
        keypair: Keypair,
        usdc_mint: Pubkey,
    ):
        self._client = AgentEscrowClient(rpc_url, keypair)
        self._usdc = usdc_mint
        self._keypair = keypair

    def tools(self) -> list[_BoundTool]:
        """Return list of tools for Swarms Agent registration."""
        return [
            _BoundTool(
                name="escrow_create",
                description=(
                    "Create a USDC escrow on Solana. "
                    "Args: seller_pubkey (str), amount_usdc (float). "
                    "Returns escrow_id on success."
                ),
                func=self._escrow_create,
            ),
            _BoundTool(
                name="escrow_release",
                description=(
                    "Release escrowed USDC to seller. "
                    "Args: escrow_id (int), seller_token_account (str). "
                    "Requires validation first."
                ),
                func=self._escrow_release,
            ),
            _BoundTool(
                name="escrow_validate",
                description=(
                    "Validate an escrow so funds can be released. "
                    "Args: escrow_id (int). Only the AI validator can do this."
                ),
                func=self._escrow_validate,
            ),
            _BoundTool(
                name="escrow_refund",
                description=(
                    "Refund an escrow to buyer (admin only). "
                    "Args: escrow_id (int), buyer_token_account (str)."
                ),
                func=self._escrow_refund,
            ),
            _BoundTool(
                name="escrow_status",
                description=(
                    "Get the current status of an escrow. "
                    "Args: escrow_id (int). Returns buyer, seller, amount, status."
                ),
                func=self._escrow_status,
            ),
            _BoundTool(
                name="solana_balance",
                description=(
                    "Check SOL and USDC token balance for the agent wallet. "
                    "Args: token_mint (str, optional, default USDC). "
                    "Returns SOL balance in lamports and token balance in base units."
                ),
                func=self._balance,
            ),
        ]

    # ─── Tool implementations ──────────────────────────────────────

    async def _escrow_create(
        self, seller_pubkey: str, amount_usdc: float
    ) -> dict[str, Any]:
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(
            rpc_url=str(self._client.rpc._provider.connection._rpc_endpoint),
            keypair=self._keypair,
            usdc_mint=self._usdc,
        )
        # USDC has 6 decimals
        base_units = int(amount_usdc * 1_000_000)
        result = await adapter.create_job_escrow(
            seller=Pubkey.from_string(seller_pubkey),
            amount_usdc=base_units,
        )
        await adapter.close()
        return {
            "success": result.success,
            "escrow_id": result.escrow_id,
            "tx_signature": result.tx_signature,
            "error": result.error,
        }

    async def _escrow_release(
        self, escrow_id: int, seller_token_account: str
    ) -> dict[str, Any]:
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(
            rpc_url=str(self._client.rpc._provider.connection._rpc_endpoint),
            keypair=self._keypair,
            usdc_mint=self._usdc,
        )
        result = await adapter.release_payment(
            escrow_id=escrow_id,
            seller_token=Pubkey.from_string(seller_token_account),
        )
        await adapter.close()
        return {
            "success": result.success,
            "tx_signature": result.tx_signature,
            "error": result.error,
        }

    async def _escrow_validate(self, escrow_id: int) -> dict[str, Any]:
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(
            rpc_url=str(self._client.rpc._provider.connection._rpc_endpoint),
            keypair=self._keypair,
            usdc_mint=self._usdc,
        )
        result = await adapter.validate_job(escrow_id=escrow_id)
        await adapter.close()
        return {
            "success": result.success,
            "tx_signature": result.tx_signature,
            "error": result.error,
        }

    async def _escrow_refund(
        self, escrow_id: int, buyer_token_account: str
    ) -> dict[str, Any]:
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(
            rpc_url=str(self._client.rpc._provider.connection._rpc_endpoint),
            keypair=self._keypair,
            usdc_mint=self._usdc,
        )
        result = await adapter.refund_job(
            escrow_id=escrow_id,
            buyer_token=Pubkey.from_string(buyer_token_account),
        )
        await adapter.close()
        return {
            "success": result.success,
            "tx_signature": result.tx_signature,
            "error": result.error,
        }

    async def _escrow_status(self, escrow_id: int) -> dict[str, Any]:
        from .swarms_shim import SwarmsEscrowAdapter
        adapter = SwarmsEscrowAdapter(
            rpc_url=str(self._client.rpc._provider.connection._rpc_endpoint),
            keypair=self._keypair,
            usdc_mint=self._usdc,
        )
        status = await adapter.get_status(escrow_id)
        await adapter.close()
        if status is None:
            return {"found": False, "error": "Escrow not found"}
        return {"found": True, **status}

    async def _balance(self, token_mint: str | None = None) -> dict[str, Any]:
        """Check SOL + token balance for the agent wallet."""
        mint = Pubkey.from_string(token_mint) if token_mint else self._usdc
        owner = self._keypair.pubkey()

        sol_resp = await self._client.rpc.get_balance(owner)
        sol_lamports = sol_resp.value or 0

        from spl.token.instructions import get_associated_token_address
        ata = get_associated_token_address(owner, mint)
        token_resp = await self._client.rpc.get_token_account_balance(ata)
        token_amount = token_resp.value.amount if token_resp.value else "0"

        return {
            "sol_lamports": sol_lamports,
            "sol_sol": sol_lamports / 1e9,
            "token_mint": str(mint),
            "token_ata": str(ata),
            "token_base_units": int(token_amount),
            "token_decimal_adjusted": int(token_amount) / 1e6 if str(mint).find("USDC") != -1 else int(token_amount) / 1e9,
        }

    async def close(self):
        await self._client.close()
