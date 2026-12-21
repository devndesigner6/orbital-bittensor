"""Read Orbital's prospective owner balance and registration slot on testnet."""

import argparse
import asyncio
import json


async def read_status(owner, netuid=None):
    import bittensor as bt

    async with bt.Subtensor(network="test") as client:
        block = await client.block()
        balance = await client.balances.get(owner)
        limit = int(await client.query(("SubtensorModule", "NetworkRateLimit")))
        last = int(await client.query(("SubtensorModule", "LastRateLimitedBlock"), [{"NetworkLastRegistered": None}]))
        cost = await client.subnets.subnet_registration_cost()
        result = {"network": "test", "owner": owner, "block": block, "balance": str(balance),
                  "registration_cost": str(cost), "blocks_until_registration": max(0, last + limit - block)}
        if netuid is not None:
            if not await client.query(("SubtensorModule", "NetworksAdded"), [netuid]):
                raise ValueError("subnet does not exist on Bittensor Testnet")
            registered = int(await client.query(("SubtensorModule", "NetworkRegisteredAt"), [netuid]))
            delay = int(await client.query(("SubtensorModule", "StartCallDelay")))
            first_emission = await client.query(("SubtensorModule", "FirstEmissionBlockNumber"), [netuid])
            burn = await client.subnets.burn(netuid)
            result.update(netuid=netuid, registered_block=registered, eligible_from=registered + delay,
                          blocks_until_activation=max(0, registered + delay - block),
                          first_emission_block=first_emission, miner_registration_cost=str(burn))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="public Bittensor coldkey SS58 address")
    parser.add_argument("--netuid", type=int)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(read_status(args.owner, args.netuid))))


if __name__ == "__main__":
    main()
