#!/usr/bin/env bash
# The whole real-world run on a fork of Arbitrum One (Tenderly Virtual TestNet
# or anvil): fund, deploy Orbital over the live stablecoins, replay real trades
# through Orbital and the live Uniswap v3 pool, and build the report from the
# receipts.
#
#   RPC=<fork rpc> [EXPLORER_TX=<tx url prefix>] script/realworld/run.sh
#
# Keys: every run signs with fresh throwaway keys held in memory.
# The fork has Arbitrum One's chain id, so anything signed here is also valid on
# the real chain: never point this at a key that holds real funds.
set -euo pipefail
cd "$(dirname "$0")/../.."
echo "== checking fork RPC =="
source script/realworld/fork.sh

export ORBITAL_REPLAY_OUTPUT="${ORBITAL_REPLAY_OUTPUT:-script/realworld}"
export ORBITAL_REPLAY_PLAN_PATH="$ORBITAL_REPLAY_OUTPUT/replay-plan.json"
export FOUNDRY_BROADCAST="${FOUNDRY_BROADCAST:-broadcast}"
[[ -d "$ORBITAL_REPLAY_OUTPUT" ]] || { echo "Replay output directory is missing" >&2; exit 1; }
forge_flags=(--broadcast --slow)
if [[ ${ORBITAL_FRESH_FORK:-0} == 1 ]]; then
  [[ $FORK == anvil && $RPC =~ ^http://127\.0\.0\.1:[0-9]+$ && ! -e $FOUNDRY_BROADCAST ]] || {
    echo "Fresh broadcasts require a new output directory on an isolated fork" >&2
    exit 1
  }
  forge_flags+=(--start-fresh --legacy --with-gas-price "$fork_gas_price")
fi
rm -f "$ORBITAL_REPLAY_PLAN_PATH" "$ORBITAL_REPLAY_OUTPUT/results.json" "$ORBITAL_REPLAY_OUTPUT/RESULTS.md"

wallet_key() {
  python3 -c 'import secrets; print("0x" + secrets.token_hex(32))'
}
echo "== creating disposable fork wallets =="
DEPLOYER_KEY=$(wallet_key)
TRADER_KEY=$(wallet_key)
DEPLOYER=$(cast wallet address "$DEPLOYER_KEY"); TRADER=$(cast wallet address "$TRADER_KEY")
echo "fork: $FORK at block $(cast block-number --rpc-url "$RPC")"
echo "deployer $DEPLOYER · trader $TRADER"

echo "== funding (issuer mint paths) =="
bash script/realworld/fund.sh "${CAPITAL_PER_ASSET:-1000000}" "$DEPLOYER"
bash script/realworld/fund.sh 3000000 "$TRADER"

echo "== deploying Orbital over live USDC, USDT0, USDG, DAI =="
forge script script/DeployReal.s.sol --rpc-url "$RPC" "${forge_flags[@]}" --private-key "$DEPLOYER_KEY" \
  | grep -E "holds|capital|OrbitalHook:|TVL|ONCHAIN"
HOOK=$(jq -r '[.transactions[] | select(.contractName == "OrbitalHook")][0].contractAddress' \
  "$FOUNDRY_BROADCAST/DeployReal.s.sol/42161/run-latest.json")
HOOK=$(cast to-check-sum-address "$HOOK")
echo "hook: $HOOK"
cast block-number --rpc-url "$RPC" > "$ORBITAL_REPLAY_OUTPUT/seed-block.txt"

echo "== replaying real trades =="
if [[ -n "${ORBITAL_REPLAY_PATH:-}" ]]; then
  [[ -f "$ORBITAL_REPLAY_PATH" ]] || { echo "Pinned replay file is missing" >&2; exit 1; }
else
  [[ -f script/realworld/replay.json ]] || { script/realworld/fetch-trades.sh; script/realworld/sample-trades.py; }
fi
HOOK=$HOOK forge script script/RealWorldReplay.s.sol --rpc-url "$RPC" "${forge_flags[@]}" \
  --private-key "$TRADER_KEY" | grep -E "trades:|sent to|worst|market price|aligned|price after|ONCHAIN"

echo "== report (from receipts) =="
python3 script/realworld/report.py
echo "wrote $ORBITAL_REPLAY_OUTPUT/RESULTS.md"
