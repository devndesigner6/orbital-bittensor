#!/usr/bin/env bash
# Shared helpers for driving a fork of Arbitrum One: a Tenderly Virtual TestNet
# or a local anvil. Sourced by the other real-world scripts.
#
#   RPC   the fork's RPC URL
#   FORK  "tenderly" or "anvil" (default: detected from the RPC)
set -euo pipefail
export FOUNDRY_DISABLE_NIGHTLY_WARNING=1

: "${RPC:?set RPC to the RPC URL of the fork}"

client=$(cast client --rpc-url "$RPC" 2>/dev/null) || { echo "Cannot identify fork RPC" >&2; exit 1; }
if [[ -z "${FORK:-}" ]]; then
  if grep -qi anvil <<< "$client"; then FORK=anvil; else
    echo "Refusing an unidentified RPC. Set FORK=tenderly for a Tenderly Virtual TestNet." >&2
    exit 1
  fi
fi
if [[ $FORK == anvil ]]; then
  grep -qi anvil <<< "$client" || { echo "FORK=anvil but RPC is not Anvil" >&2; exit 1; }
elif [[ $FORK == tenderly ]]; then
  [[ $RPC =~ ^https://[^/]+\.tenderly\.(co|dev)(/|$) ]] || {
    echo "FORK=tenderly requires a Tenderly-hosted Virtual TestNet RPC" >&2; exit 1;
  }
else
  echo "FORK must be anvil or tenderly" >&2; exit 1
fi

[[ "$(cast chain-id --rpc-url "$RPC")" == "42161" ]] || { echo "RPC is not an Arbitrum One fork" >&2; exit 1; }

fork_gas_price=
cast_fee_flags=()
if [[ $FORK == anvil && $RPC =~ ^http://127\.0\.0\.1:[0-9]+$ && ${ORBITAL_FRESH_FORK:-0} == 1 ]]; then
  # The pinned local block has a base fee even when the archive serves no fee history.
  base_fee=$(cast block latest --rpc-url "$RPC" --json | jq -er '(.data // .).baseFeePerGas')
  [[ $base_fee =~ ^0x[0-9a-fA-F]+$ ]] || { echo "Invalid pinned fork base fee" >&2; exit 1; }
  fork_gas_price=$((2 * base_fee + 1000000000))
  cast_fee_flags=(--legacy --gas-price "$fork_gas_price")
fi

# Live contracts (see ArbitrumOne.sol).
USDC=0xaf88d065e77c8cC2239327C5EDb3A432268e5831
USDT0=0xFd086bC7CD5C481DCC9C85ebE478A1C0b69FCbb9
USDG=0x004B506865409877C9fA29bfb1ebA929984B9bbC
DAI=0xDA10009cBd5D07dd0CeCc66161FC93D7c9000da1

# Issuer roles, read from the tokens themselves.
USDC_MASTER_MINTER=$(cast call $USDC 'masterMinter()(address)' --rpc-url "$RPC")
USDC_PAUSER=$(cast call $USDC 'pauser()(address)' --rpc-url "$RPC")
USDC_BLACKLISTER=$(cast call $USDC 'blacklister()(address)' --rpc-url "$RPC")
USDT0_MINTER=$(cast call $USDT0 'oftContract()(address)' --rpc-url "$RPC")
USDT0_OWNER=$(cast call $USDT0 'owner()(address)' --rpc-url "$RPC")
USDG_ADMIN=$(cast call $USDG 'owner()(address)' --rpc-url "$RPC")
USDG_SUPPLY=$(cast call $USDG 'supplyControl()(address)' --rpc-url "$RPC")
DAI_GATEWAY=0x467194771dAe2967Aef3ECbEDD3Bf9a310C76C65   # Arbitrum's L2 DAI gateway, a DAI ward

# Let `who` send transactions on the fork, with gas money.
impersonate() {
  local who=$1
  if [[ $FORK == anvil ]]; then
    cast rpc anvil_impersonateAccount "$who" --rpc-url "$RPC" >/dev/null
    cast rpc anvil_setBalance "$who" 0x56BC75E2D63100000 --rpc-url "$RPC" >/dev/null
  else
    # A Virtual TestNet accepts unsigned transactions from any address.
    cast rpc tenderly_setBalance "[\"$who\"]" 0x56BC75E2D63100000 --raw --rpc-url "$RPC" >/dev/null
  fi
}

# Send as `from` (impersonated). Prints the transaction hash; fails on revert.
send_as() {
  local from=$1; shift
  impersonate "$from"
  local out status
  if ! out=$(cast send --from "$from" --unlocked --rpc-url "$RPC" "${cast_fee_flags[@]}" --json "$@" 2>&1); then
    printf 'Fork transaction %s failed: %s\n' "$2" "$out" >&2
    return 1
  fi
  status=$(printf '%s' "$out" | jq -r '(.data // .).status')
  if [[ $status != 0x1 ]]; then echo "reverted: $*" >&2; return 1; fi
  printf '%s' "$out" | jq -er '(.data // .).transactionHash'
}
