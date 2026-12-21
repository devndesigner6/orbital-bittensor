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

For a miner and validator on the same machine, set `ORBITAL_LOCAL_MINER_HOTKEY` to the independently registered miner's hotkey on the validator. Its loopback address defaults to port 18091. The validator still checks the on-chain hotkey and verifies signed replies. For public discovery, verify outside reachability before publishing the axon with `serve-axon`.

The uniform ladder smoke test replayed [one finalized Arbitrum swap](https://arbiscan.io/tx/0x3967771fa3f57fa10501dc52226de01ccd1f3417cb6f3d51d80675d59c01a610) of 2,000 USDC through both pools on a local fork. Orbital returned 2,001.005696 USDT0 at 309,615 gas. Uniswap v3 returned 2,001.014271 USDT0 at 132,821 gas. The output difference was −0.04285 bps. The local Orbital receipt transaction was `0xce182b2e7674c8876d0f8fb2efd58837e713e31e36bb179e2331c8aa38f6eafd`. This verifies one fork replay and its receipt accounting.

Set `ORBITAL_STATE_PATH` to the validator's SQLite file, `ORBITAL_FORK_RPC` to an Arbitrum archive RPC, and `ORBITAL_X402_RECIPIENT` to the receiving wallet's Bittensor EVM address. Start the forecast API from this directory with `uvicorn forecast_api:create_app --factory` after installing `requirements-api.txt`.

The forecast endpoint returns HTTP 503 until it has an active forecast and prior settled miner scores. The ladder endpoint is free. The forecast costs 0.001 test TAO on Bittensor EVM Testnet, chain 945. Bittensor subnet emissions are independent of these purchases.

1. Request `GET /v1/forecast` and base64 decode `PAYMENT-REQUIRED`. Read its `orbital-tao-transfer` offer.
2. Check `eip155:945`, then send an EVM transaction with the offer's `payTo`, `amount` in atomic units, and `extra.transactionData`.
3. Retry the endpoint with a base64 JSON `PAYMENT-SIGNATURE` header containing `x402Version: 2`, the original `resource`, the original offer as `accepted`, and `payload.transactionHash`. Retry the same proof if the server returns HTTP 425 while the chain finalizes it.
4. Decode the successful response's `PAYMENT-RESPONSE` header for the chain and transaction hash. The quote is valid for one finalized transfer. Its original response can be retrieved for one day.

This scheme uses x402 v2 HTTP messages with an Orbital client adapter. Stock x402 clients need support for this scheme to pay in native TAO.
