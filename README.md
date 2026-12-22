# Orbital

**Orbital** is a Bittensor Testnet subnet (`NetUID 744`) for stablecoin liquidity optimization and depeg-risk forecasting.

Miners submit capital allocations across **31 fixed depeg bands** and **7-day USDC/USDT0 depeg probabilities**. Validators replay candidate allocations against finalized Arbitrum One trades and seeded depeg stress waves on the actual [Orbital Uniswap v4 hook](ENGINE.md) (`src/OrbitalHook.sol`) and a Uniswap v3 benchmark, score forecasts with out-of-sample Brier skill, and set rank-based commit-reveal weights on Bittensor Testnet.

[Live website](https://orbitapool.xyz/) · [Subnet dashboard](https://orbitapool.xyz/app/subnet) · [Open app](https://orbitapool.xyz/app/swap) · [Engine docs](ENGINE.md) · [Subnet runbook](subnet/PLAN.md)

**Team:** Hemanth Peddada (lead) · C Sai Prathyun Gupta

## Live Testnet Evidence (`NetUID 744`)

| Evidence | Reference |
| --- | --- |
| Subnet | Bittensor Testnet `NetUID 744` (`commit_reveal_weights_enabled = true`, `tempo = 360`) |
| Registration | Extrinsic `8693936-0006` (`1.0` test TAO + `0.001731779` fee) |
| Activation | Extrinsic `8693962-0006` (first emission block `8693963`) |
| Miner 1 (`baseline`) | Extrinsic `8696276-0007` (`5C4jeLWenNUukoyNzavqLAd7it8NF2hCDLje76b55XWaoB2x`) |
| Miner 2 (`tight`) | Extrinsic `8713591-0007` (`5Dfh88pMF3LjYcU39sk69hvcNQm94wgmNTeJmjb3B3r2a9zz`) |
| Miner 3 (`tail_hedged`) | Extrinsic `8713597-0007` (`5EsSVgNns2wAtnfmWV7eDPrF1NWCG5XkdiGQP7YGMePvsoX8`) |
| Replay input | [Arbitrum One USDC/USDT0 swap](https://arbiscan.io/tx/0x3967771fa3f57fa10501dc52226de01ccd1f3417cb6f3d51d80675d59c01a610) |

The three strategies use separate registered hotkeys under one operator. The dashboard publishes the winning ladder after the validator verifies applied weights on-chain. A paid forecast needs scored forecast history and a configured test TAO receiver.

## Repository Structure

All core modules live directly at the repository root:

```text
.
├── subnet/            Bittensor v11 miners, validator, scoring, fork evaluator, forecast API
├── frontend/          Next.js 16 web app (orbitapool.xyz): /app/subnet, swap, pools, positions
├── src/               OrbitalHook.sol, SoulboundShares.sol, sphere/torus math, cross-chain settler
├── script/            Foundry deploy scripts and Arbitrum One real-world fork replay runner
├── test/              205 Foundry tests (solvency invariant, mixed decimals, issuer freeze, solver)
├── lib/               Foundry submodules (forge-std, uniswap-hooks, hookmate)
├── deployments.json   Deployed hook and token addresses per chain
├── foundry.toml       Solidity 0.8.30 (via_ir, cancun) config
├── ENGINE.md          Full Orbital Uniswap v4 hook design, math, and contract deployments
├── BASE_MAINNET.md    Base mainnet launch checklist and fork verification notes
└── FEEDBACK.md        Uniswap v4 developer feedback
```

## Incentive Mechanism

Every epoch follows **Commit → Observe → Reveal → Replay & Settle** (`EpochSchedule(360, 60, 60)` on Bittensor blocks):

- **70% Ladder Score** — blended from three fork replay sets against a uniform-ladder baseline and a Uniswap v3 benchmark:
  - **20%** finalized historical Arbitrum One swaps
  - **50%** unseen Arbitrum One swaps occurring *after* commit close
  - **30%** worst quarter of seeded depeg stress scenarios
- **30% Forecast Score** — out-of-sample Brier skill against a base-rate forecast across the miner's latest eight resolved 7-day USDC/USDT0 outcomes.
- **Anti-gaming:**
  - Hash commit-reveal binds epoch and salt before unseen trades occur.
  - Per-band allocation cap of **50%** (`500,000 ppm`).
  - Near-copy filter rejects later submissions within **1%** (`10,000 ppm`) L1 allocation distance of an earlier valid commit.
  - Rank-based weights (`rank_weights`) share ties and require at least two distinct eligible miners.
  - `commit_reveal_weights_enabled` timelocks validator weights; the public API serves `/v1/ladder` only after weights are confirmed `applied` on-chain.

## Run Miners, Validator, and API

```sh
git submodule update --init --recursive
forge build
python -m pip install -r subnet/requirements.txt
python -m unittest discover -s subnet -p 'test_*.py' -v
```

Set:

- `ORBITAL_NETUID=744`
- `ORBITAL_MARKET_RPC` — Arbitrum One RPC
- `ORBITAL_FORK_RPC` — Arbitrum One archive RPC (validator and `replay_report.py`)
- `BT_WALLET` and `BT_WALLET_HOTKEY` — registered Bittensor Testnet wallet/hotkey
- `ORBITAL_STATE_PATH` — dedicated SQLite file per process
- `ORBITAL_MINER_STRATEGY` — `baseline`, `tight`, or `tail_hedged` (miners)
- `ORBITAL_LOCAL_MINERS` — optional comma-separated `hotkey:port` pairs for loopback discovery on the validator

From `subnet/`:

```sh
# Miner
uvicorn miner_server:testnet_app --factory --host 127.0.0.1 --port 18091

# Validator
python validator_worker.py

# Standalone strategy comparison report (no weights submitted)
python replay_report.py --market-rpc "$ORBITAL_MARKET_RPC" --fork-rpc "$ORBITAL_FORK_RPC" --out replay-results.json

# Public ladder & paid forecast API
pip install -r requirements-api.txt
ORBITAL_X402_RECIPIENT="<bt-evm-address>" uvicorn forecast_api:create_app --factory
```

### Paid Forecast API (`GET /v1/forecast`)

`GET /v1/ladder` is free and returns the latest confirmed allocation. `GET /v1/forecast` uses x402 v2 HTTP headers (`PAYMENT-REQUIRED` → `PAYMENT-SIGNATURE` → `PAYMENT-RESPONSE`) with Orbital's `orbital-tao-transfer` adapter (**0.001 test TAO** on Bittensor EVM Testnet, chain `945`). See [subnet/PLAN.md](subnet/PLAN.md) for the step-by-step payment flow.

## Run the Website (`frontend/`)

```sh
cd frontend
npm ci
npm run dev
```

Set `ORBITAL_SUBNET_API_URL` to point `/app/subnet` at the validator API. Without it, `/app/subnet` still reads live `NetUID 744` participants and block height directly from Bittensor EVM Testnet (`0x...0802` metagraph precompile).

## Run the Liquidity Engine Tests (Foundry)

```sh
forge build
forge test
```

See [ENGINE.md](ENGINE.md) for sphere/torus math, fixed-band mechanics, issuer-freeze protection, cross-chain ERC-7683 settlement, and testnet contract addresses.
