// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {Vm} from "forge-std/Vm.sol";
import {IPoolManager} from "@uniswap/v4-core/src/interfaces/IPoolManager.sol";
import {Currency} from "@uniswap/v4-core/src/types/Currency.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";

import {DeployTestnetScript} from "../script/DeployTestnet.s.sol";
import {OrbitalHook} from "../src/OrbitalHook.sol";

contract WhitechainDeployForkTest is Test {
    using SafeERC20 for IERC20;

    address private constant POOL_MANAGER = 0x2717A6EcB743d3eFb6b66c7eA7759717d38d3c21;
    address private constant FUNDED_HOLDER = 0xFfD76ff981cc7EA15EE2F67680815763C4C7683E;

    function test_fork_deploys_three_real_stables_in_address_order() public {
        vm.createSelectFork("whitechain_sepolia", 13_668_564);
        assertEq(block.chainid, 1874);
        vm.setEnv("WHITECHAIN_SEPOLIA", "true");
        vm.setEnv("V4_POOL_MANAGER", vm.toString(POOL_MANAGER));
        vm.setEnv("V4_ROUTER", vm.toString(address(0)));
        vm.setEnv("HYPERLANE_MAILBOX", vm.toString(address(0)));
        vm.setEnv("CAPITAL_PER_ASSET", "100");

        address[3] memory assets = [
            0x5Eb541ba8A2DD841aF7864c3389162a23ddA8401,
            0xaa7962d073935D387e8d442DA1D7149C81388f46,
            0xcedfB56113143d55b2358b8CFbB0dEB5Ad2f55a7
        ];
        for (uint256 i; i < assets.length; ++i) {
            vm.prank(FUNDED_HOLDER);
            IERC20(assets[i]).safeTransfer(address(this), 200e6);
        }

        DeployTestnetScript script = new DeployTestnetScript();
        vm.recordLogs();
        script.run();

        uint256 initialized;
        OrbitalHook hook;
        Vm.Log[] memory logs = vm.getRecordedLogs();
        for (uint256 i; i < logs.length; ++i) {
            if (logs[i].emitter != POOL_MANAGER || logs[i].topics[0] != IPoolManager.Initialize.selector) continue;
            (,, address initializedHook,,) = abi.decode(logs[i].data, (uint24, int24, address, uint160, int24));
            if (initialized == 0) hook = OrbitalHook(initializedHook);
            assertEq(initializedHook, address(hook));
            ++initialized;
        }
        assertEq(initialized, 3, "each pair must be initialized");
        assertEq(hook.N(), assets.length);
        for (uint8 i; i < assets.length; ++i) {
            Currency currency = hook.assetAt(i);
            assertEq(Currency.unwrap(currency), assets[i]);
            assertEq(hook.scaleOf(i), 1e12);
            uint256 claim = IPoolManager(POOL_MANAGER).balanceOf(address(hook), currency.toId());
            assertGt(claim, 0, "real asset must be seeded");
            assertEq(claim, 200e6 - IERC20(assets[i]).balanceOf(address(this)));
        }
    }
}
