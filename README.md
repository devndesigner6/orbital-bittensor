# Orbital

Orbital is a Bittensor Testnet subnet for stablecoin liquidity. Miners propose allocations across 31 depeg bands and forecast USDC/USDT0 risk. Validators replay the allocations against finalized trades, score forecasts against outcomes, and submit weights on testnet.

[Live website](https://orbitapool.xyz/) · [Open app](https://orbitapool.xyz/app/swap) · [Subnet dashboard](https://orbitapool.xyz/app/subnet) · [Subnet source](subnet) · [Frontend](frontend) · [Replay engine](orbitalHook/src)

**Team:** Hemanth Peddada (lead) and C Sai Prathyun Gupta.

| Testnet evidence | Reference |
| --- | --- |
| Subnet | NetUID 744 |
| Registration | Extrinsic `8693936-0006` |
| Activation | Extrinsic `8693962-0006` |
| Miner registration | Extrinsic `8696276-0007` |
| Replay input | [Finalized Arbitrum One USDC/USDT0 swap](https://arbiscan.io/tx/0x3967771fa3f57fa10501dc52226de01ccd1f3417cb6f3d51d80675d59c01a610) |

## Website

```sh
cd frontend
npm ci
npm run dev
```

Open Launch App to reach Swap, Pools, Positions, and Transactions. The Subnet tab shows live participants and the latest allocation without a wallet. Set `ORBITAL_SUBNET_API_URL` to connect the public results API when running locally. A settled ladder requires a scored epoch and a weight submission. Forecasts resolve over seven days.

## Miner, validator and API

```sh
git submodule update --init --recursive
forge build --root orbitalHook
python -m pip install -r subnet/requirements.txt
python -m unittest discover -s subnet -p 'test_*.py'
```

Set `ORBITAL_NETUID=744`, `ORBITAL_MARKET_RPC` to an Arbitrum One RPC, and `BT_WALLET` and `BT_WALLET_HOTKEY` for each registered worker. Give each worker its own `ORBITAL_STATE_PATH`. The validator also needs an archive RPC in `ORBITAL_FORK_RPC`.

From `subnet`, start the miner with `uvicorn miner_server:testnet_app --factory` and the validator with `python validator_worker.py`. For the API, install `requirements-api.txt` and run `uvicorn forecast_api:create_app --factory`. Point the API's `ORBITAL_STATE_PATH` at a validator database it can read. Keep wallet and payment state on the operator's machine.

See the [subnet runbook](subnet/PLAN.md) for scoring, replay evidence and the native test TAO forecast payment flow. See the [hook documentation](orbitalHook/README.md) for the liquidity engine.
