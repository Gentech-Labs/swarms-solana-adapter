"""Async Anchor client for AgentEscrow program.

Requires:
    pip install solana solders anchorpy
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

from anchorpy import Program, Provider, Wallet
from anchorpy.program.namespace.instruction import Instruction
from solana.rpc.async_api import AsyncClient
from solana.rpc.commitment import Confirmed
from solders.keypair import Keypair
from solders.pubkey import Pubkey
from solders.system_program import ID as SYS_PROGRAM_ID
from spl.token.constants import TOKEN_PROGRAM_ID

_PROGRAM_ID = Pubkey.from_string("DKx16ixPG4XojEMvs3S1etMfFgpAFbon4H7r9XjgU6ij")

# Discriminators (Anchor 8-byte sighash)
_DISC_INIT = bytes([175, 175, 109, 31, 13, 152, 155, 237])
_DISC_CREATE = bytes([253, 215, 165, 116, 36, 108, 68, 80])
_DISC_VALIDATE = bytes([235, 101, 241, 108, 67, 136, 145, 37])
_DISC_VALIDATE_SIG = bytes([92, 246, 73, 91, 205, 97, 151, 92])
_DISC_RELEASE = bytes([225, 88, 91, 108, 126, 52, 2, 26])
_DISC_REFUND = bytes([199, 139, 203, 146, 192, 150, 53, 218])
_DISC_UPDATE_VAL = bytes([105, 192, 4, 98, 236, 115, 108, 192])

CONFIG_SEED = b"config"
ESCROW_SEED = b"escrow"
VAULT_SEED = b"vault"


class AgentEscrowClient:
    """Async client wrapping AgentEscrow Solana program.

    Example::

        client = AgentEscrowClient(
            rpc_url="https://api.devnet.solana.com",
            keypair=my_keypair,
        )
        await client.initialize(usdc_mint, ai_validator)
        escrow_id = await client.create_escrow(seller, amount_usdc)
        await client.validate_work(escrow_id)
        await client.release_funds(escrow_id, seller_token_account)
    """

    def __init__(
        self,
        rpc_url: str,
        keypair: Keypair,
        program_id: Pubkey = _PROGRAM_ID,
    ):
        self.rpc = AsyncClient(rpc_url, commitment=Confirmed)
        self.keypair = keypair
        self.wallet = Wallet(keypair)
        self.program_id = program_id
        self._provider = Provider(self.rpc, self.wallet)
        # Lazy-load Program after IDL fetch
        self._prog: Program | None = None

    async def _program(self) -> Program:
        if self._prog is None:
            idl = await self._fetch_idl()
            self._prog = Program(idl, self.program_id, self._provider)
        return self._prog

    async def _fetch_idl(self) -> dict[str, Any]:
        # Try embedded first, then on-chain
        embedded = Path(__file__).with_name("idl.json")
        if embedded.exists():
            return json.loads(embedded.read_text())
        resp = await self.rpc.get_account_info(
            Pubkey.find_program_address(
                [b"idl", bytes(self.program_id)], self.program_id
            )[0]
        )
        if resp.value is None:
            raise RuntimeError("IDL not found on-chain and no embedded IDL")
        raw = resp.value.data
        # Skip 8-byte anchor discriminator if present
        if len(raw) > 8:
            raw = raw[8:]
        return json.loads(raw.decode("utf-8"))

    # ─── PDA helpers ──────────────────────────────────────────────

    def config_pda(self) -> tuple[Pubkey, int]:
        return Pubkey.find_program_address([CONFIG_SEED], self.program_id)

    def escrow_pda(self, escrow_id: int) -> tuple[Pubkey, int]:
        id_bytes = escrow_id.to_bytes(8, "little")
        return Pubkey.find_program_address([ESCROW_SEED, id_bytes], self.program_id)

    def vault_pda(self, escrow_id: int) -> tuple[Pubkey, int]:
        id_bytes = escrow_id.to_bytes(8, "little")
        return Pubkey.find_program_address(
            [ESCROW_SEED, id_bytes, VAULT_SEED], self.program_id
        )

    # ─── Instructions ─────────────────────────────────────────────

    async def initialize(
        self,
        usdc_mint: Pubkey,
        ai_validator: Pubkey,
    ) -> str:
        """Initialize EscrowConfig (admin only, run once per deployment)."""
        config, _ = self.config_pda()
        ix = await (await self._program()).rpc["initialize"](
            ai_validator,
            ctx={
                "accounts": {
                    "admin": self.wallet.public_key,
                    "config": config,
                    "usdc_mint": usdc_mint,
                    "ai_validator": ai_validator,
                    "system_program": SYS_PROGRAM_ID,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    async def create_escrow(
        self,
        seller: Pubkey,
        amount: int,
        usdc_mint: Pubkey,
    ) -> int:
        """Create new escrow and return its sequential ID.

        Args:
            seller: Recipient of released funds.
            amount: USDC amount in base units (6 decimals).
            usdc_mint: SPL USDC mint address.
        """
        config, _ = self.config_pda()

        # Read current escrow count from config account
        config_data = await self.rpc.get_account_info(config)
        if config_data.value is None:
            raise RuntimeError("EscrowConfig not initialized")
        # Read current escrow count from config account with safe deserialization
        raw = config_data.value.data
        parsed = self._deserialize_config(raw)
        escrow_count = parsed["escrow_count"]
        escrow_id = escrow_count

        escrow, _ = self.escrow_pda(escrow_id)
        vault, _ = self.vault_pda(escrow_id)
        buyer_token = self._derive_ata(self.wallet.public_key, usdc_mint)

        ix = await (await self._program()).rpc["create_escrow"](
            amount,
            ctx={
                "accounts": {
                    "buyer": self.wallet.public_key,
                    "config": config,
                    "escrow": escrow,
                    "buyer_token": buyer_token,
                    "vault": vault,
                    "usdc_mint": usdc_mint,
                    "seller": seller,
                    "token_program": TOKEN_PROGRAM_ID,
                    "system_program": SYS_PROGRAM_ID,
                },
                "signers": [self.keypair],
            },
        )
        return escrow_id

    async def validate_work(self, escrow_id: int) -> str:
        """Direct validator call (validator keypair signs tx)."""
        config, _ = self.config_pda()
        escrow, _ = self.escrow_pda(escrow_id)

        ix = await (await self._program()).rpc["validate_work"](
            ctx={
                "accounts": {
                    "submitter": self.wallet.public_key,
                    "config": config,
                    "escrow": escrow,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    async def validate_with_signature(
        self,
        escrow_id: int,
        timestamp: int,
    ) -> str:
        """Submit Ed25519 precompile validation (anyone can forward)."""
        config, _ = self.config_pda()
        escrow, _ = self.escrow_pda(escrow_id)

        ix = await (await self._program()).rpc["validate_with_signature"](
            timestamp,
            ctx={
                "accounts": {
                    "submitter": self.wallet.public_key,
                    "config": config,
                    "escrow": escrow,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    async def release_funds(
        self,
        escrow_id: int,
        seller_token: Pubkey,
    ) -> str:
        """Release USDC from vault to seller (buyer or admin)."""
        config, _ = self.config_pda()
        escrow, _ = self.escrow_pda(escrow_id)
        vault, _ = self.vault_pda(escrow_id)

        ix = await (await self._program()).rpc["release_funds"](
            ctx={
                "accounts": {
                    "authority": self.wallet.public_key,
                    "config": config,
                    "escrow": escrow,
                    "vault": vault,
                    "seller_token": seller_token,
                    "token_program": TOKEN_PROGRAM_ID,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    async def refund_buyer(
        self,
        escrow_id: int,
        buyer_token: Pubkey,
    ) -> str:
        """Refund buyer (admin only)."""
        config, _ = self.config_pda()
        escrow, _ = self.escrow_pda(escrow_id)
        vault, _ = self.vault_pda(escrow_id)

        ix = await (await self._program()).rpc["refund_buyer"](
            ctx={
                "accounts": {
                    "admin": self.wallet.public_key,
                    "config": config,
                    "escrow": escrow,
                    "vault": vault,
                    "buyer_token": buyer_token,
                    "token_program": TOKEN_PROGRAM_ID,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    async def update_validator(self, new_validator: Pubkey) -> str:
        """Update AI validator pubkey (admin only)."""
        config, _ = self.config_pda()

        ix = await (await self._program()).rpc["update_validator"](
            ctx={
                "accounts": {
                    "admin": self.wallet.public_key,
                    "config": config,
                    "new_validator": new_validator,
                },
                "signers": [self.keypair],
            },
        )
        return str(ix)

    # ─── Read methods ─────────────────────────────────────────────

    async def get_escrow(self, escrow_id: int) -> dict | None:
        """Fetch deserialized Escrow account."""
        escrow, _ = self.escrow_pda(escrow_id)
        resp = await self.rpc.get_account_info(escrow)
        if resp.value is None:
            return None
        program = await self._program()
        return program.account["Escrow"].parse(resp.value.data)

    async def get_config(self) -> dict | None:
        """Fetch deserialized EscrowConfig account."""
        config, _ = self.config_pda()
        resp = await self.rpc.get_account_info(config)
        if resp.value is None:
            return None
        program = await self._program()
        return program.account["EscrowConfig"].parse(resp.value.data)

    # ─── Helpers ────────────────────────────────────────────────────

    @staticmethod
    def _deserialize_config(data: bytes) -> dict[str, Any]:
        """Parse EscrowConfig account data with bounds checks."""
        MIN_LEN = 113
        if len(data) < MIN_LEN:
            raise ValueError(
                f"EscrowConfig data too short: {len(data)} bytes (need {MIN_LEN})"
            )
        offset = 104  # After discriminator(8)+admin(32)+ai_validator(32)+usdc_mint(32)
        escrow_count = int.from_bytes(data[offset : offset + 8], "little")
        bump = data[offset + 8] if len(data) > offset + 8 else 0
        return {"escrow_count": escrow_count, "bump": bump, "data_length": len(data)}

    @staticmethod
    def _derive_ata(owner: Pubkey, mint: Pubkey) -> Pubkey:
        """Derive Associated Token Account address."""
        from spl.token.instructions import get_associated_token_address
        return get_associated_token_address(owner, mint)

    async def close(self):
        await self.rpc.close()
