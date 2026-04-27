"""PDA derivation helpers matching Anchor program seeds."""

from solders.pubkey import Pubkey

PROGRAM_ID = Pubkey.from_string("DKx16ixPG4XojEMvs3S1etMfFgpAFbon4H7r9XjgU6ij")
CONFIG_SEED = b"config"
ESCROW_SEED = b"escrow"
VAULT_SEED = b"vault"


def derive_config_pda(program_id: Pubkey = PROGRAM_ID) -> tuple[Pubkey, int]:
    """Derive the singleton EscrowConfig PDA."""
    return Pubkey.find_program_address([CONFIG_SEED], program_id)


def derive_escrow_pda(escrow_id: int, program_id: Pubkey = PROGRAM_ID) -> tuple[Pubkey, int]:
    """Derive per-escrow state PDA from sequential ID."""
    id_bytes = escrow_id.to_bytes(8, "little")
    return Pubkey.find_program_address([ESCROW_SEED, id_bytes], program_id)


def derive_vault_pda(escrow_id: int, program_id: Pubkey = PROGRAM_ID) -> tuple[Pubkey, int]:
    """Derive SPL token vault PDA for an escrow."""
    id_bytes = escrow_id.to_bytes(8, "little")
    return Pubkey.find_program_address([ESCROW_SEED, id_bytes, VAULT_SEED], program_id)
