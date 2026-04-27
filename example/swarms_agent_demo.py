"""Example: Swarms agent using swarms-solana-adapter to escrow payment for a task.

Run::

    python example_worker.py \
        --rpc https://api.devnet.solana.com \
        --keypair ~/.config/solana/id.json \
        --usdc 4zMMC9srt5U5rfB4YLy5gikQqVnANJq9a9vT8t9aC4tC \
        --seller <WORKER_PUBKEY> \
        --amount 5000000
"""

import argparse
import asyncio
import json
import sys

from solders.keypair import Keypair
from solders.pubkey import Pubkey

from swarms_solana_adapter import SwarmsEscrowAdapter


async def main():
    parser = argparse.ArgumentParser(description="AgentEscrow Swarms adapter example")
    parser.add_argument("--rpc", required=True)
    parser.add_argument("--keypair", required=True, help="Path to Solana keypair JSON")
    parser.add_argument("--usdc", required=True, help="USDC mint pubkey")
    parser.add_argument("--seller", required=True, help="Worker/seller pubkey")
    parser.add_argument("--amount", type=int, required=True, help="USDC base units")
    args = parser.parse_args()

    with open(args.keypair) as f:
        secret = json.load(f)
    keypair = Keypair.from_bytes(bytes(secret))

    usdc_mint = Pubkey.from_string(args.usdc)
    seller = Pubkey.from_string(args.seller)

    adapter = SwarmsEscrowAdapter(
        rpc_url=args.rpc,
        keypair=keypair,
        usdc_mint=usdc_mint,
    )

    print(f"[Agent] Creating escrow for {args.amount} USDC base units ...")
    result = await adapter.create_job_escrow(seller=seller, amount_usdc=args.amount)

    if not result:
        print(f"[Agent] Escrow creation FAILED: {result.error}")
        sys.exit(1)

    print(f"[Agent] Escrow created! ID = {result.escrow_id}")

    # Example: fetch status
    status = await adapter.get_status(result.escrow_id)
    print(f"[Agent] Status: {status}")

    await adapter.close()


if __name__ == "__main__":
    asyncio.run(main())
