# Swarms ↔ Solana Adapter

Async Python bridge between [Swarms](https://github.com/kyegomez/swarms) agents and the GenTech **agent-escrow** Solana program.

## Install

```bash
pip install swarms-solana-adapter
```

## Quickstart

```python
import asyncio
from swarms_solana_adapter import AgentEscrowClient

async def main():
    from solders.keypair import Keypair
    keypair = Keypair()  # or load from file

    client = AgentEscrowClient(
        rpc_url="https://api.devnet.solana.com",
        keypair=keypair,
    )

    # Create escrow: lock 10 USDC for seller
    escrow_id = await client.create_escrow(
        seller=Pubkey.from_string("SellerPubkeyHere"),
        amount=10_000_000,  # 10 USDC (6 decimals)
        usdc_mint=Pubkey.from_string("4zMMC9srt5U5rfB4YLy5gikQqVnANJq9a9vT8t9aC4tC"),
    )
    print(f"Created escrow #{escrow_id}")

    # Check status
    escrow = await client.get_escrow(escrow_id)
    print(escrow)

    await client.close()

asyncio.run(main())
```

## Swarms Agent Integration

```python
from swarms import Agent
from swarms_solana_adapter import SwarmsEscrowAdapter, SwarmsTool

adapter = SwarmsEscrowAdapter(
    rpc_url="https://api.devnet.solana.com",
    keypair=Keypair(),
    usdc_mint=Pubkey.from_string("4zMMC9srt5U5rfB4YLy5gikQqVnANJq9a9vT8t9aC4tC"),
)

# Full Swarms agent toolkit registration
toolkit = SwarmsTool(
    rpc_url="https://api.devnet.solana.com",
    keypair=kp,
    usdc_mint=usdc_mint,
)

agent = Agent(
    name="SolanaEscrowAgent",
    tools=toolkit.tools(),
    system_prompt="You manage USDC escrows on Solana.",
)

# Agent autonomously calls on-chain functions via natural language:
agent.run("Create a 5 USDC escrow for seller XYZ.")
```

## Architecture

| File | Role |
|------|------|
| `client.py` | Low-level async Anchor client with raw discriminators |
| `accounts.py` | PDA derivation helpers (config, escrow, vault) |
| `swarms_shim.py` | `SwarmsEscrowAdapter` — agent-friendly wrapper with `EscrowResult` |
| `swarms_tool.py` | `SwarmsTool` — `@tool` decorators for Swarms Agent auto-registration |
| `idl.json` | Bundled Anchor IDL (program: `DKx16ixPG4XojEMvs3S1etMfFgpAFbon4H7r9XjgU6ij`) |

## Program Methods Wrapped

- `initialize` — init config (admin)
- `create_escrow` — buyer deposits USDC
- `release_funds` — release to seller (post-validation)
- `refund_buyer` — refund buyer (admin only)
- `validate_work` — direct validator signature
- `validate_with_signature` — Ed25519 precompile validation

## Dev Status

- [x] IDL bundled
- [x] Async client with raw discriminators (no anchorpy runtime dependency)
- [x] PDA derivation helpers
- [x] `SwarmsEscrowAdapter` with structured `EscrowResult`
- [x] CLI example
- [ ] Live devnet tests
- [ ] PyPI publish
- [ ] E2E Swarms agent demo
