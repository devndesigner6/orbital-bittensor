# Base mainnet launch

This launch uses Base chain 8453, real USDC, USDS and bridged DAI, and Base's existing v4 contracts. The signing wallet owns the hook and the initial LP shares. The deployer must approve the final seed budget and transaction simulation before any broadcast. Keep signing keys in a local keystore or hardware wallet.

| Role | Address |
| --- | --- |
| PoolManager | `0x498581fF718922c3f8e6A244956aF099B2652b2b` |
| Hookmate V4Router04 | `0x15c40591096E938FE2A62515A7f4B8f4349D1DEE` |
| V4Quoter | `0xE1A6C5803e3c44368b171BD680c7D32dfc92CA47` |
| Permit2 | `0x000000000022D473030F116dDEE9F6B43aC78BA3` |

| Asset | Address | Decimals | Hook index |
| --- | --- | --- | --- |
| DAI | `0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb` | 18 | 0 |
| USDS | `0x820C137fa70C8691f0e44Dc420a5e53c168921Dc` | 18 | 1 |
| USDC | `0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913` | 6 | 2 |

Sources: [Uniswap v4 deployments](https://developers.uniswap.org/docs/protocols/v4/deployments), pinned `hookmate/constants/AddressConstants.sol`, [Circle USDC addresses](https://developers.circle.com/stablecoins/usdc-contract-addresses), [Spark Base registry](https://github.com/sparkdotfi/spark-address-registry/blob/master/src/Base.sol), [Superchain DAI registry](https://github.com/ethereum-optimism/ethereum-optimism.github.io/blob/master/data/DAI/data.json).

## Funding and signing

Gas is paid in native ETH on Base. A target of `C` whole tokens per asset seeds approximately `3 * C` dollars at peg. This is a capital allocation, separate from deployment fees. No capital amount is selected by default.

The script requires `C * 10^decimals * 1.01 + 8` raw units of each asset as a conservative balance and approval budget. It deposits only the eight-band ladder's actual requirements and revokes seed allowances afterward. For a 100-token example, required balances are 101 USDC plus 8 micro-USDC, 101 USDS plus 8 wei, and 101 DAI plus 8 wei. The excess remains in the wallet. This example is not authorization to spend.

Provide the public deployer address, select a capital amount, and prepare a local Foundry keystore. Never put a private key or a keystore password in chat, command output, or Git. Do not use a browser wallet's address as a CLI sender unless its signer is available locally or through a supported hardware wallet.

## Checks and simulation

Run from the repository root. Keep solc 0.8.30, via IR, optimizer 200 and the Cancun EVM target. Mainnet preparation changes scripts and frontend configuration, not `src/` math.

```powershell
forge build
forge test
forge test --match-contract BaseMainnetForkTest -vv
```

The fork regression pins block 65,596,774 and transfers real tokens from existing holders only inside the fork. It exercises the deployment script, three pool initialization events, index order, mixed decimals, bounded seed approvals, six swap directions, canonical quotes, exact output, multi-hop, band crossing and complete LP withdrawal. Fork addresses and logs are not live deployment evidence.

Set these public values locally, then simulate without broadcasting:

```powershell
$env:DEPLOYER = '<your public 0x address>'
$env:CAPITAL_PER_ASSET = '<approved whole token amount>'
if ((cast chain-id --rpc-url base) -ne '8453') { throw 'Wrong chain' }
forge script script/DeployBase.s.sol:DeployBaseScript --rpc-url base --sender $env:DEPLOYER --sig 'run(address,uint256)' $env:DEPLOYER $env:CAPITAL_PER_ASSET -vvv
```

Use a reliable Base RPC for production; the public endpoint is rate limited. Recheck chain ID, bytecode, decimals, balances and gas estimates immediately before spending. Review every simulated transaction, including linked library deployments. Each transaction must fit the network's current transaction gas limit; the total test harness gas is not a transaction estimate. Account for both L2 execution fees and L1 data fees.

After approval, repeat that exact simulation with `--account <local-keystore-name> --broadcast --slow`. Reassert chain 8453 first. If a broadcast partially succeeds, inspect its receipts and use Foundry's resume workflow. Do not blindly rerun deployment: CREATE2 mining could select another hook address.

## Verification and activation

1. Save public receipts for linked libraries, hook creation, three PoolManager `Initialize` events and all eight seed mints. Record actual blocks and gas; retain the private Foundry broadcast cache locally.
2. Verify the hook and linked libraries on a Base explorer using the exact compiler, linked addresses, constructor arguments and settings from the broadcast artifacts. Check owner, N=3, fee=100, assetAt, scaleOf, positive claims and zero residual seed allowances through read calls.
3. Execute small, budgeted mainnet swaps covering all pairs and directions, exact output, mixed decimals and multi-hop. Record input/output, quoted versus executed output, peg-relative loss including fees, and receipt gas. A band-crossing mainnet trade needs a separate explicit amount approval. Follow with an LP exit test.
4. Add the actual `8453` record to `deployments.json`, including the hook receipt's deployment block, infrastructure above and the three sorted asset indices. Leave Hyperlane fields omitted or zero. Base settlement is same-chain only.
5. The frontend reads this record directly and validates its basket before activating Base as the primary chain. It never uses an invented hook address. Set `NEXT_PUBLIC_BASE_RPC_URL` for production traffic. Keep `vercel.json`; Vercel must include repository files outside its `frontend/` root so the shared registry is available.
6. Build and test the frontend, then publish. Confirm a wallet swap and add/remove liquidity on Base, successful receipts and Base explorer links. Check HTML metadata and the generated social preview card.

The existing suite and fork regression are engineering checks, not an independent security audit. Complete an independent review before soliciting substantial public liquidity. The owner can pause swaps and deposits; LP exits remain available. A frontend rollback does not reverse on-chain transactions or user token approvals.

## Recorded fork evidence

Block 65,596,774, 100 units seeded per asset. Every canonical quoter result matched execution exactly. These are local simulations; gas below measures a warm router call, excludes transaction overhead and L1 data fees, and is not a mainnet receipt.

| Direction | Input | Output | Loss vs peg, bps including fee | Warm call gas |
| --- | --- | --- | --- | --- |
| DAI to USDS | 1 DAI | 0.999897594485535843 USDS | 1.024055 | 296,942 |
| DAI to USDC | 1 DAI | 0.999895 USDC | 1.050000 | 251,474 |
| USDS to DAI | 1 USDS | 0.999904811047401428 DAI | 0.951889 | 295,996 |
| USDS to USDC | 1 USDS | 0.999895 USDC | 1.050000 | 257,164 |
| USDC to DAI | 1 USDC | 0.999904811006891664 DAI | 0.951889 | 307,656 |
| USDC to USDS | 1 USDC | 0.999902405503445921 USDS | 0.975944 | 261,178 |

Exact-output and two-hop swaps passed. A 75 DAI trade crossed into boundary liquidity. Collecting fees and burning all eight LP positions succeeded after restoring the pre-crossing snapshot. Four guards rejected wrong chain, wrong sender, zero seed and an unfunded wallet.
