"""Tests for swarms-solana-adapter.

Run with pytest (requires dev dependencies):
    pip install -e ".[dev]"
    pytest tests/ -v
"""

import pytest
from solders.pubkey import Pubkey

from swarms_solana_adapter.accounts import (
    PROGRAM_ID,
    derive_config_pda,
    derive_escrow_pda,
    derive_vault_pda,
)
from swarms_solana_adapter.swarms_shim import EscrowResult


def test_derive_config_pda():
    pda, bump = derive_config_pda()
    assert isinstance(pda, Pubkey)
    assert 0 <= bump < 256


def test_derive_escrow_pda():
    pda, bump = derive_escrow_pda(0)
    assert isinstance(pda, Pubkey)
    assert 0 <= bump < 256

    # Different IDs --> different PDAs
    pda2, _ = derive_escrow_pda(1)
    assert pda != pda2


def test_derive_vault_pda():
    vault, bump = derive_vault_pda(42)
    assert isinstance(vault, Pubkey)
    assert 0 <= bump < 256

    # Vault != Escrow for same ID
    escrow, _ = derive_escrow_pda(42)
    assert vault != escrow


def test_escrow_result_success():
    r = EscrowResult(success=True, escrow_id=7, tx_signature="abc123")
    assert bool(r) is True
    assert r.escrow_id == 7


def test_escrow_result_failure():
    r = EscrowResult(success=False, error="insufficient funds")
    assert bool(r) is False
    assert r.error == "insufficient funds"


# TODO: Add live devnet tests once validator program is deployed.
# pytest.mark.asyncio
# async def test_create_escrow_devnet(...)
