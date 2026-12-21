// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Script, console2} from "forge-std/Script.sol";
import {MockERC20} from "solmate/src/test/utils/mocks/MockERC20.sol";

import {IPoolManager} from "@uniswap/v4-core/src/interfaces/IPoolManager.sol";
import {Currency} from "@uniswap/v4-core/src/types/Currency.sol";
import {IUniswapV4Router04} from "hookmate/interfaces/router/IUniswapV4Router04.sol";
import {AddressConstants} from "hookmate/constants/AddressConstants.sol";
import {V4RouterDeployer} from "hookmate/artifacts/V4Router.sol";

import {OrbitalHook} from "../src/OrbitalHook.sol";
import {TierLadder} from "./lib/TierLadder.sol";
import {OrbitalDeploy} from "./lib/OrbitalDeploy.sol";
import {OrbitalIntentSettler} from "../src/crosschain/OrbitalIntentSettler.sol";
import {IMailbox} from "../src/crosschain/IHyperlane.sol";

/// @notice Testnet deploy: OrbitalHook, all pair pools, seeded liquidity, and
///         the ERC-7683 settler when a Hyperlane Mailbox is available.
///
/// @dev This script:
///        - resolves PoolManager/Router from `AddressConstants` by chainId rather
///          than hardcoding Unichain Sepolia
///        - uses REALISTIC MIXED DECIMALS (USDC/USDT 6, DAI/FRAX 18) so the hook's
///          `_scale` conversion path is exercised, not bypassed
///        - seeds the shared `TierLadder`: six concentrated bands whose depth
///          tapers away from the peg, plus a small full-range backstop
///        - also deploys the intent settler when the chain has a Hyperlane
///          Mailbox, so one run per chain is enough
///
///      Optional env: HYPERLANE_MAILBOX (unset = no settler; the chain is
///                                       same-chain only)
///                    V4_POOL_MANAGER   (override; needed on chains hookmate
///                                       does not know, e.g. Robinhood testnet)
///                    V4_ROUTER         (override; needed where no canonical
///                                       router exists)
///                    WHITECHAIN_SEPOLIA (required on chain 1874; use existing stablecoins
///                                        and deploy a router if V4_ROUTER is unset)
///                    CAPITAL_PER_ASSET (required on Whitechain Sepolia, whole tokens)
///
///      forge script script/DeployTestnet.s.sol --rpc-url base_sepolia \
///          --broadcast --private-key $PRIVATE_KEY
contract DeployTestnetScript is Script {
    uint8 internal constant N = 4;
    uint256 internal constant WHITECHAIN_SEPOLIA_ID = 1874;
    address internal constant WHITECHAIN_POOL_MANAGER = 0x2717A6EcB743d3eFb6b66c7eA7759717d38d3c21;

    string[4] internal SYMBOLS = ["USDC", "USDT", "DAI", "FRAX"];
    string[4] internal NAMES = ["USD Coin", "Tether USD", "Dai Stablecoin", "Frax"];
    uint8[4] internal DECIMALS = [6, 6, 18, 18];


    function run() external {
        bool whitechain = block.chainid == WHITECHAIN_SEPOLIA_ID;
        require(vm.envOr("WHITECHAIN_SEPOLIA", false) == whitechain, "Whitechain mode requires chain 1874");
        address mailbox = vm.envOr("HYPERLANE_MAILBOX", address(0));
        require(!whitechain || mailbox == address(0), "Whitechain Sepolia is same-chain only");

        address pm = vm.envOr("V4_POOL_MANAGER", address(0));
        require(!whitechain || pm == WHITECHAIN_POOL_MANAGER, "set the Whitechain Sepolia PoolManager");
        if (pm == address(0)) pm = AddressConstants.getPoolManagerAddress(block.chainid);
        address rt = vm.envOr("V4_ROUTER", address(0));
        if (rt == address(0) && !whitechain) rt = AddressConstants.getV4SwapRouterAddress(block.chainid);
        address permit2 = OrbitalDeploy.PERMIT2;

        require(pm.code.length > 0, "no PoolManager on this chain");
        require(rt.code.length > 0 || (whitechain && rt == address(0)), "no V4Router on this chain");
        require(permit2.code.length > 0, "no Permit2 on this chain");
        require(
            vm.envOr("CREATE2_DEPLOYER", OrbitalDeploy.CREATE2_FACTORY).code.length > 0,
            "no CREATE2 deployer on this chain"
        );
        require(mailbox == address(0) || mailbox.code.length > 0, "no Mailbox at HYPERLANE_MAILBOX");

        uint256 capitalPerAsset = whitechain ? vm.envUint("CAPITAL_PER_ASSET") * 1 ether : TierLadder.DEFAULT_CAPITAL_PER_ASSET;
        require(capitalPerAsset > 0, "seed capital must be positive");
        if (whitechain) vm.startBroadcast(msg.sender);
        else vm.startBroadcast();

        if (rt == address(0)) rt = V4RouterDeployer.deploy(pm, permit2);
        Currency[] memory assets = whitechain ? _whitechainAssets() : _deployTokens();
        // Chains without the canonical deterministic deployer pass their own
        // CREATE2 factory, so the hook's permission-flag address can still be mined.
        address create2Deployer = vm.envOr("CREATE2_DEPLOYER", OrbitalDeploy.CREATE2_FACTORY);
        OrbitalHook hook = OrbitalDeploy.deployHook(IPoolManager(pm), assets, msg.sender, create2Deployer);
        OrbitalDeploy.initPools(IPoolManager(pm), hook, assets);
        OrbitalDeploy.seed(hook, assets, capitalPerAsset);
        OrbitalIntentSettler settler;
        if (mailbox != address(0)) {
            settler =
                new OrbitalIntentSettler(address(hook), IUniswapV4Router04(payable(rt)), IMailbox(mailbox), msg.sender);
        }

        vm.stopBroadcast();

        _report(hook, settler, assets, pm, rt, mailbox);
    }

    function _whitechainAssets() internal pure returns (Currency[] memory) {
        address[] memory tokens = new address[](3);
        tokens[0] = 0x5Eb541ba8A2DD841aF7864c3389162a23ddA8401; // USDC.e
        tokens[1] = 0xcedfB56113143d55b2358b8CFbB0dEB5Ad2f55a7; // USDT
        tokens[2] = 0xaa7962d073935D387e8d442DA1D7149C81388f46; // USDT.e
        return OrbitalDeploy.sorted(tokens);
    }

    // ─────────────────────────────────────────────────────────────

    function _deployTokens() internal returns (Currency[] memory sorted) {
        MockERC20[4] memory raw;
        for (uint8 i = 0; i < N; ++i) {
            raw[i] = new MockERC20(NAMES[i], SYMBOLS[i], DECIMALS[i]);
            // Mint plenty: seeding takes ~1.5M per asset at these tiers.
            raw[i].mint(msg.sender, 100_000_000 * (10 ** DECIMALS[i])); // >> the 1.25M/asset the seed consumes
        }
        address[] memory addrs = new address[](N);
        for (uint8 i = 0; i < N; ++i) addrs[i] = address(raw[i]);
        sorted = OrbitalDeploy.sorted(addrs);
    }

    function _report(
        OrbitalHook hook,
        OrbitalIntentSettler settler,
        Currency[] memory assets,
        address pm,
        address rt,
        address mailbox
    ) internal view {
        OrbitalDeploy.report(hook, assets, pm, rt);
        if (address(settler) != address(0)) {
            console2.log("IntentSettler: ", address(settler));
            console2.log("mailbox:       ", mailbox);
            console2.log("localDomain:   ", settler.localDomain());
        } else {
            console2.log("IntentSettler:  none (no HYPERLANE_MAILBOX; same-chain only)");
        }
    }
}
