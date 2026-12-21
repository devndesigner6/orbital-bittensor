// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Script, console2} from "forge-std/Script.sol";
import {IPoolManager} from "@uniswap/v4-core/src/interfaces/IPoolManager.sol";
import {Currency} from "@uniswap/v4-core/src/types/Currency.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {IERC20Metadata} from "@openzeppelin/contracts/token/ERC20/extensions/IERC20Metadata.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {OrbitalHook} from "../src/OrbitalHook.sol";
import {OrbitalDeploy} from "./lib/OrbitalDeploy.sol";
import {TierLadder} from "./lib/TierLadder.sol";

/// @notice Base mainnet deployment over real USDC, USDS and bridged DAI.
/// @dev Requires an explicit deployer and capital per asset in whole token units.
///      Run without --broadcast first. Sign using a local Foundry keystore.
contract DeployBaseScript is Script {
    using SafeERC20 for IERC20;

    address internal constant POOL_MANAGER = 0x498581fF718922c3f8e6A244956aF099B2652b2b;
    address internal constant ROUTER = 0x15c40591096E938FE2A62515A7f4B8f4349D1DEE;
    address internal constant QUOTER = 0xE1A6C5803e3c44368b171BD680c7D32dfc92CA47;

    function run(address deployer, uint256 capital) external returns (OrbitalHook hook) {
        require(block.chainid == 8453, "Base mainnet only (8453)");
        require(deployer != address(0) && msg.sender == deployer, "DEPLOYER must match --sender");
        require(capital > 0, "explicit nonzero seed required");
        require(POOL_MANAGER.code.length > 0 && ROUTER.code.length > 0, "Base v4 infrastructure missing");
        require(QUOTER.code.length > 0 && OrbitalDeploy.PERMIT2.code.length > 0, "Base quoter/Permit2 missing");
        require(OrbitalDeploy.CREATE2_FACTORY.code.length > 0, "Base CREATE2 factory missing");

        // Source addresses: Circle's USDC registry, Spark's Base address registry,
        // and the Optimism superchain token list. Never substitute test tokens.
        address[] memory tokens = new address[](3);
        tokens[0] = 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913; // native USDC, 6 decimals
        tokens[1] = 0x820C137fa70C8691f0e44Dc420a5e53c168921Dc; // USDS, 18 decimals
        tokens[2] = 0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb; // bridged DAI, 18 decimals
        Currency[] memory assets = OrbitalDeploy.sorted(tokens);
        uint256[] memory budgets = new uint256[](3);
        for (uint256 i; i < 3; ++i) {
            address token = Currency.unwrap(assets[i]);
            require(token.code.length > 0, "Base token missing");
            uint8 decimals = IERC20Metadata(token).decimals();
            require(decimals == (i == 2 ? 6 : 18), "unexpected Base token decimals");
            uint256 raw = capital * 10 ** decimals;
            // Eight deposits round up independently. Reserve a 1% balance buffer
            // plus eight raw units; only the ladder's actual deposits are spent.
            budgets[i] = raw + raw / 100 + 8;
            require(IERC20(token).balanceOf(deployer) >= budgets[i], "insufficient real seed balance");
            console2.log("token / required raw balance:", token, budgets[i]);
        }
        console2.log("Base mainnet deployer and owner:", deployer);
        console2.log("seed target per asset (whole units):", capital);

        // All preflight checks run before the first transaction is recorded.
        require(block.chainid == 8453, "Base mainnet only (8453)");
        vm.startBroadcast(deployer);
        hook = OrbitalDeploy.deployHook(IPoolManager(POOL_MANAGER), assets, deployer);
        OrbitalDeploy.initPools(IPoolManager(POOL_MANAGER), hook, assets);
        for (uint256 i; i < 3; ++i) IERC20(tokens[i]).forceApprove(address(hook), budgets[i]);
        TierLadder.seed(hook, 3, capital * 1e18);
        for (uint256 i; i < 3; ++i) IERC20(tokens[i]).forceApprove(address(hook), 0);
        vm.stopBroadcast();

        OrbitalDeploy.report(hook, assets, POOL_MANAGER, ROUTER);
        console2.log("V4Quoter:", QUOTER);
    }
}
