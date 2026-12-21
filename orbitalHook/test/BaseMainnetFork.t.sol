// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {Test} from "forge-std/Test.sol";
import {Vm} from "forge-std/Vm.sol";
import {IPoolManager} from "@uniswap/v4-core/src/interfaces/IPoolManager.sol";
import {IHooks} from "@uniswap/v4-core/src/interfaces/IHooks.sol";
import {PoolKey} from "@uniswap/v4-core/src/types/PoolKey.sol";
import {Currency} from "@uniswap/v4-core/src/types/Currency.sol";
import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {IUniswapV4Router04} from "hookmate/interfaces/router/IUniswapV4Router04.sol";
import {PathKey} from "hookmate/interfaces/router/PathKey.sol";
import {IV4Quoter} from "@uniswap/v4-periphery/src/interfaces/IV4Quoter.sol";

import {DeployBaseScript} from "../script/DeployBase.s.sol";
import {OrbitalHook} from "../src/OrbitalHook.sol";
import {TierLadder} from "../script/lib/TierLadder.sol";
import {BandLib} from "../src/libraries/BandLib.sol";

contract BaseMainnetForkTest is Test {
    using SafeERC20 for IERC20;

    address private constant PM = 0x498581fF718922c3f8e6A244956aF099B2652b2b;
    address private constant ROUTER = 0x15c40591096E938FE2A62515A7f4B8f4349D1DEE;
    address private constant QUOTER = 0xE1A6C5803e3c44368b171BD680c7D32dfc92CA47;
    address private constant DAI = 0x50c5725949A6F0c72E6C4a641F24049A917DB0Cb;
    address private constant USDS = 0x820C137fa70C8691f0e44Dc420a5e53c168921Dc;
    address private constant USDC = 0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913;
    address private constant PSM = 0x1601843c5E9bC251A3272907010AFa41Fa18347E;
    address private constant DAI_HOLDER = 0xC18F50d6A832f12F6DcAaeEe8D0c87A65B96787E;

    function setUp() public {
        vm.createSelectFork("base", 65_596_774);
        assertEq(block.chainid, 8453);
    }

    function test_real_basket_deploy_swap_and_exit() public {
        // These are ordinary transfers from existing holders, confined to the fork.
        vm.prank(DAI_HOLDER);
        IERC20(DAI).safeTransfer(address(this), 300 ether);
        vm.startPrank(PSM);
        IERC20(USDS).safeTransfer(address(this), 300 ether);
        IERC20(USDC).safeTransfer(address(this), 300e6);
        vm.stopPrank();

        address[3] memory tokens = [DAI, USDS, USDC];
        uint256[3] memory initial;
        for (uint256 i; i < 3; ++i) initial[i] = IERC20(tokens[i]).balanceOf(address(this));

        vm.recordLogs();
        new DeployBaseScript().run(address(this), 100);
        Vm.Log[] memory logs = vm.getRecordedLogs();
        OrbitalHook hook;
        uint256 initialized;
        for (uint256 i; i < logs.length; ++i) {
            if (logs[i].emitter != PM || logs[i].topics[0] != IPoolManager.Initialize.selector) continue;
            (,, address candidate,,) = abi.decode(logs[i].data, (uint24, int24, address, uint160, int24));
            if (initialized == 0) hook = OrbitalHook(candidate);
            assertEq(candidate, address(hook));
            ++initialized;
        }
        assertEq(initialized, 3, "all three pairs initialized");
        assertEq(hook.N(), 3);
        assertEq(hook.owner(), address(this));
        for (uint8 i; i < 3; ++i) {
            assertEq(Currency.unwrap(hook.assetAt(i)), tokens[i]);
            assertEq(hook.scaleOf(i), i == 2 ? 1e12 : 1);
            uint256 claim = IPoolManager(PM).balanceOf(address(hook), hook.assetAt(i).toId());
            assertGt(claim, 0);
            assertEq(claim, initial[i] - IERC20(tokens[i]).balanceOf(address(this)));
            assertEq(IERC20(tokens[i]).allowance(address(this), address(hook)), 0, "seed approval revoked");
            IERC20(tokens[i]).forceApprove(ROUTER, type(uint256).max);
        }

        // Six directions cover both 18/18 and 6/18 decimal pairs on the live router.
        for (uint8 i; i < 3; ++i) {
            for (uint8 j; j < 3; ++j) {
                if (i == j) continue;
                uint256 amountIn = i == 2 ? 1e6 : 1 ether;
                uint256 expected = j == 2 ? 1e6 : 1 ether;
                (uint256 quoted,) = IV4Quoter(QUOTER).quoteExactInputSingle(
                    IV4Quoter.QuoteExactSingleParams(_key(hook, i, j), i < j, uint128(amountIn), "")
                );
                uint256 beforeOut = IERC20(tokens[j]).balanceOf(address(this));
                uint256 gasBefore = gasleft();
                IUniswapV4Router04(payable(ROUTER)).swapExactTokensForTokens(
                    amountIn, expected * 99 / 100, i < j, _key(hook, i, j), "", address(this), block.timestamp
                );
                emit log_named_uint("swap gas (fork, warm state)", gasBefore - gasleft());
                uint256 received = IERC20(tokens[j]).balanceOf(address(this)) - beforeOut;
                assertEq(received, quoted, "canonical quoter matches execution");
                assertApproxEqAbs(received, expected, expected * 3 / 10_000 + 1, "peg output within 3 bps");
                emit log_named_uint("input asset index", i);
                emit log_named_uint("output asset index", j);
                emit log_named_uint("input raw", amountIn);
                emit log_named_uint("output raw", received);
                emit log_named_int("peg loss bps times 1e6 (includes fee)",
                    (int256(expected) - int256(received)) * 1e10 / int256(expected));
            }
        }

        // Exact output through the same production router.
        uint256 beforeUSDC = IERC20(USDC).balanceOf(address(this));
        IUniswapV4Router04(payable(ROUTER)).swapTokensForExactTokens(
            10_000, 0.0101 ether, true, _key(hook, 0, 2), "", address(this), block.timestamp
        );
        assertEq(IERC20(USDC).balanceOf(address(this)) - beforeUSDC, 10_000);

        PathKey[] memory path = new PathKey[](2);
        path[0] = PathKey(Currency.wrap(USDS), 0, 1, IHooks(address(hook)), "");
        path[1] = PathKey(Currency.wrap(USDC), 0, 1, IHooks(address(hook)), "");
        IUniswapV4Router04(payable(ROUTER)).swapExactTokensForTokens(
            0.01 ether, 9_900, Currency.wrap(DAI), path, address(this), block.timestamp
        );

        uint256 snapshot = vm.snapshotState();
        IUniswapV4Router04(payable(ROUTER)).swapExactTokensForTokens(
            75 ether, 1, true, _key(hook, 0, 2), "", address(this), block.timestamp
        );
        (,,, uint256 kBound,) = hook.slot0();
        assertGt(kBound, 0, "large trade must cross into boundary liquidity");
        assertTrue(vm.revertToState(snapshot));

        for (uint256 t; t < 8; ++t) {
            uint256 band = BandLib.bandOf(TierLadder.bound(t));
            uint256 shares = hook.balanceOf(address(this), band);
            assertGt(shares, 0);
            hook.collect(band);
            hook.removeLiquidity(band, shares, new uint256[](3), block.timestamp);
            assertEq(hook.balanceOf(address(this), band), 0);
        }
        for (uint256 i; i < 3; ++i) {
            uint256 finalBalance = IERC20(tokens[i]).balanceOf(address(this));
            assertApproxEqAbs(finalBalance, initial[i], i == 2 ? 100 : 0.0001 ether);
        }
    }

    function test_rejects_wrong_chain_before_deployment() public {
        DeployBaseScript script = new DeployBaseScript();
        vm.chainId(1875);
        vm.expectRevert("Base mainnet only (8453)");
        script.run(address(this), 100);
    }

    function test_rejects_sender_mismatch_before_deployment() public {
        DeployBaseScript script = new DeployBaseScript();
        vm.expectRevert("DEPLOYER must match --sender");
        script.run(address(123), 100);
    }

    function test_rejects_zero_seed_before_deployment() public {
        DeployBaseScript script = new DeployBaseScript();
        vm.expectRevert("explicit nonzero seed required");
        script.run(address(this), 0);
    }

    function test_rejects_unfunded_wallet_before_deployment() public {
        DeployBaseScript script = new DeployBaseScript();
        vm.expectRevert("insufficient real seed balance");
        script.run(address(this), 100);
    }

    function _key(OrbitalHook hook, uint8 i, uint8 j) private view returns (PoolKey memory) {
        return PoolKey(hook.assetAt(i < j ? i : j), hook.assetAt(i < j ? j : i), 0, 1, IHooks(address(hook)));
    }
}
