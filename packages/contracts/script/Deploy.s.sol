// SPDX-License-Identifier: Apache-2.0
pragma solidity ^0.8.24;

import {Script, console2} from "forge-std/Script.sol";
import {AnchorRegistry} from "../src/AnchorRegistry.sol";

/// @title DeployAnchorRegistry
/// @notice Deploys AnchorRegistry with constructor-pinned institutional publisher addresses.
/// @dev Required environment variable:
///      - INITIAL_PUBLISHERS: comma-separated list of authorized EVM publisher addresses
///        matching the deployment's trust-root.json (e.g. "0x...,0x...").
///      Private keys must NEVER be committed to git; pass via Foundry keystore (--account)
///      or external signer / RPC flags at deployment time.
contract DeployAnchorRegistry is Script {
    function run() external returns (AnchorRegistry registry) {
        address[] memory initialPublishers = vm.envAddress("INITIAL_PUBLISHERS", ",");
        require(initialPublishers.length > 0, "INITIAL_PUBLISHERS must be non-empty");

        vm.startBroadcast();
        registry = new AnchorRegistry(initialPublishers);
        vm.stopBroadcast();

        console2.log("AnchorRegistry deployed at:", address(registry));
        console2.log("Chain ID:", block.chainid);
        console2.log("Pinned authorized publishers count:", initialPublishers.length);
        for (uint256 i = 0; i < initialPublishers.length; ++i) {
            console2.log("  publisher:", initialPublishers[i]);
        }
    }
}
