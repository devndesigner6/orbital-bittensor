# Orbital subnet implementation

1. Validate and persist miner commitments and seven-day forecasts. Check deterministic serialization, replay windows, and Brier scoring.
2. Obtain finalized trades from authenticated EVM RPCs with chain IDs, source addresses, blocks, hashes, and token decimals verified against deployment records. Reject stale or reorganized inputs.
3. Evaluate each 31-band allocation using the actual Orbital hook on an isolated fork. Record fee, execution, liquidity, risk and gas metrics, normalize against precommitted baselines, and verify deterministic outcomes.
4. Build Bittensor v11 signed miner and validator transport, authorization against the metagraph, epoch scheduling, durable state, scoring and testnet weight submissions. Validate failures and prevent any mainnet writes.
5. Register and start a Bittensor testnet subnet with the owner's controlled wallet after balance and registration cost are verified; record its NetUID and transaction receipts.
6. Connect the existing Orbital frontend to actual subnet and pool data. Preserve the original interface and real wallet interactions, showing only verified supported chains.
7. Run contracts, subnet, integration and frontend tests. Publish the new repository and dedicated Vercel project; use a Render service for long-running workers if needed.

Aurora and Monad require verified contracts and deployments before being enabled. Existing registry entries require live confirmation. Never store secret keys in this repository.
## Testnet payment and verification

Orbital registered on Bittensor Testnet at NetUID 744. The `NetworkAdded` event was recorded in block 8693936, and the registration extrinsic was `8693936-0006`. The registration cost was 1 test TAO and the fee was 0.001731779 test TAO. The on-chain name was set to Orbital in extrinsic `8693954-0006`.

Activation was confirmed in extrinsic `8693962-0006`. The chain recorded the first emission block as 8693963. Set `ORBITAL_NETUID=744` on the miner and validator. The website reads `ORBITAL_SUBNET_API_URL` for the validator's settled ladder.

The first independent miner, hotkey `5C4jeLWenNUukoyNzavqLAd7it8NF2hCDLje76b55XWaoB2x`, registered in extrinsic `8696276-0007` with a burn of 0.011219790 test TAO. Its health endpoint confirmed registration from the Bittensor Testnet metagraph.

Three strategies run from registered hotkeys: baseline (extrinsic `8696276-0007`), tight (`8713591-0007`), and tail hedged (`8713597-0007`). These hotkeys share one miner operator. Set `ORBITAL_MINER_STRATEGY` to `baseline`, `tight`, or `tail_hedged` per process. Use separate SQLite files per miner. A validator running on the same host can discover them through `ORBITAL_LOCAL_MINERS`, a comma-separated list of registered `hotkey:port` pairs.

The validator opens the observation window after commitments close and accepts reveals after observation. Fixed Bittensor block timestamps select finalized Arbitrum boundary blocks, including when a worker restarts during the current or following epoch. Evaluation uses historical trades (20%), unseen trades (50%), and the worst quarter of seeded stress scenarios (30%). Stress inputs are generated and labeled separately from real Arbitrum events. Each candidate is measured using the same receipt-based Orbital and Uniswap v3 fork runner.

Scores use a 50% band cap and reject later ladders within 1% total allocation distance of an earlier eligible submission. Weights use ranks, share ties, and require at least two distinct eligible miners. The 30% forecast component uses each miner's latest eight resolved seven-day outcomes available before the ladder window. A miner waiting for its first result receives no forecast skill credit. The API waits for the chain to apply timelocked weights before serving the result.

To reproduce a strategy comparison independently of testnet emissions, run `python replay_report.py --market-rpc <arbitrum-rpc> --fork-rpc <archive-rpc> --out replay-results.json` from this folder. Pass `--end-block` to reuse the report's finalized block. This reports fork evidence and does not submit weights.

The validator saves completed replay results next to its SQLite state in a `.replays` directory. Retries reuse results only for the same revision, allocation, pinned input and final mark. After the validator confirms a weight row on-chain, run `python forecast_api.py /path/to/validator.sqlite3` to export the public allocation and rankings. Save successful output as `subnet/settled-ladder.json` and deploy the API to publish it. Keep the validator database and active forecasts private.

The replay workflow can use a repository Actions secret named `ORBITAL_ARCHIVE_RPC`. Set the local validator's `ORBITAL_FORK_RPC` to the same archive-capable endpoint through its private environment. Forecast resolution uses finalized Swap logs, including the last swap at or before the forecast start for the opening price.

The first resolved forecast evidence is for epoch `24166`. The seven-day window opened at [Arbitrum block 534973468](https://arbiscan.io/block/534973468) and closed at [block 537057760](https://arbiscan.io/block/537057760), hash `0x5afeecde815aa2825c243ddc968f7c9aebe8ff60cf9c1c41b737265238696cfe`. The registered baseline hotkey `5C4jeLWenNUukoyNzavqLAd7it8NF2hCDLje76b55XWaoB2x` recorded Brier skill `10001492723/13258435008470` against the reference forecast. This outcome scores the forecast component for one miner. The ladder weights follow a separate, completed competition replay.

For a miner and validator on the same machine, set `ORBITAL_LOCAL_MINER_HOTKEY` to the independently registered miner's hotkey on the validator. Its loopback address defaults to port 18091. The validator still checks the on-chain hotkey and verifies signed replies. For public discovery, verify outside reachability before publishing the axon with `serve-axon`.

The uniform ladder smoke test replayed [one finalized Arbitrum swap](https://arbiscan.io/tx/0x3967771fa3f57fa10501dc52226de01ccd1f3417cb6f3d51d80675d59c01a610) of 2,000 USDC through both pools on a local fork. Orbital returned 2,001.005696 USDT0 at 309,615 gas. Uniswap v3 returned 2,001.014271 USDT0 at 132,821 gas. The output difference was −0.04285 bps. The local Orbital receipt transaction was `0xce182b2e7674c8876d0f8fb2efd58837e713e31e36bb179e2331c8aa38f6eafd`. This verifies one fork replay and its receipt accounting.

Set `ORBITAL_STATE_PATH` to the validator's SQLite file, `ORBITAL_FORK_RPC` to an Arbitrum archive RPC, and `ORBITAL_X402_RECIPIENT` to the receiving wallet's Bittensor EVM address. Start the forecast API from this directory with `uvicorn forecast_api:create_app --factory` after installing `requirements-api.txt`.

The forecast endpoint returns HTTP 503 until it has an active forecast and prior settled miner scores. The ladder endpoint is free. The forecast costs 0.001 test TAO on Bittensor EVM Testnet, chain 945. Bittensor subnet emissions are independent of these purchases.

1. Request `GET /v1/forecast` and base64 decode `PAYMENT-REQUIRED`. Read its `orbital-tao-transfer` offer.
2. Check `eip155:945`, then send an EVM transaction with the offer's `payTo`, `amount` in atomic units, and `extra.transactionData`.
3. Retry the endpoint with a base64 JSON `PAYMENT-SIGNATURE` header containing `x402Version: 2`, the original `resource`, the original offer as `accepted`, and `payload.transactionHash`. Retry the same proof if the server returns HTTP 425 while the chain finalizes it.
4. Decode the successful response's `PAYMENT-RESPONSE` header for the chain and transaction hash. The quote is valid for one finalized transfer. Its original response can be retrieved for one day.

This scheme uses x402 v2 HTTP messages with an Orbital client adapter. Stock x402 clients need support for this scheme to pay in native TAO.
