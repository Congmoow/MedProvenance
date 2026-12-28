// SPDX-License-Identifier: Apache-2.0
pragma solidity ^0.8.24;

import {Test} from "forge-std/Test.sol";
import {Vm} from "forge-std/Vm.sol";
import {AnchorRegistry} from "../src/AnchorRegistry.sol";

/// @dev Stateful invariant handler mixing first anchors, duplicate replays,
///      conflicting payloads, and unauthorized callers.
contract AnchorRegistryHandler is Test {
    AnchorRegistry public immutable registry;
    address public immutable primaryPublisher;
    address public immutable secondaryPublisher;
    address public immutable unauthorizedCaller;
    bytes32 internal immutable hashAlgorithmSha256;
    uint16 internal immutable manifestSchemaV3;
    uint16 internal immutable merkleSchemaV1;
    bytes32 internal immutable canonicalizationRfc8785Jcs;

    bytes32[] public recordedDigests;
    mapping(bytes32 => AnchorRegistry.Anchor) internal expectedSnapshots;

    constructor(
        AnchorRegistry _registry,
        address _primaryPublisher,
        address _secondaryPublisher,
        address _unauthorizedCaller
    ) {
        registry = _registry;
        primaryPublisher = _primaryPublisher;
        secondaryPublisher = _secondaryPublisher;
        unauthorizedCaller = _unauthorizedCaller;
        hashAlgorithmSha256 = _registry.HASH_ALGORITHM_SHA256();
        manifestSchemaV3 = _registry.MANIFEST_SCHEMA_V3();
        merkleSchemaV1 = _registry.MERKLE_SCHEMA_V1();
        canonicalizationRfc8785Jcs = _registry.CANONICALIZATION_RFC8785_JCS();
    }

    function recordedCount() external view returns (uint256) {
        return recordedDigests.length;
    }

    function recordedDigestAt(uint256 index) external view returns (bytes32) {
        return recordedDigests[index];
    }

    function expectedSnapshot(
        bytes32 digest
    ) external view returns (AnchorRegistry.Anchor memory) {
        return expectedSnapshots[digest];
    }

    function actionAnchorNew(
        uint128 rawDataset,
        uint128 rawCommit,
        uint128 rawParent,
        bytes32 manifestDigest,
        bytes32 merkleRoot,
        bytes32 commitmentDigest,
        uint64 fileCount,
        bool useSecondary,
        uint32 warpDelta
    ) external {
        bytes32 datasetId = bytes32(uint256(bound(rawDataset, 1, type(uint128).max)));
        bytes32 commitId = bytes32(uint256(bound(rawCommit, 1, type(uint128).max)));
        bytes32 parentId = rawParent == 0 ? bytes32(0) : bytes32(uint256(rawParent));
        if (parentId == commitId) {
            parentId = bytes32(0);
        }
        if (manifestDigest == bytes32(0)) manifestDigest = keccak256("m");
        if (merkleRoot == bytes32(0)) merkleRoot = keccak256("r");
        if (commitmentDigest == bytes32(0)) commitmentDigest = keccak256("c");
        fileCount = uint64(bound(fileCount, 0, registry.MAX_SAFE_FILE_COUNT()));

        vm.warp(block.timestamp + uint256(bound(warpDelta, 0, 3600)));

        address caller = useSecondary ? secondaryPublisher : primaryPublisher;
        bool existedBefore = registry.getAnchor(datasetId, commitId).exists ||
            _digestExists(commitmentDigest);

        vm.prank(caller);
        try
            registry.anchorVersion(
                datasetId,
                commitId,
                parentId,
                manifestDigest,
                merkleRoot,
                commitmentDigest,
                fileCount,
                hashAlgorithmSha256,
                manifestSchemaV3,
                merkleSchemaV1,
                canonicalizationRfc8785Jcs,
                caller
            )
        {
            if (!existedBefore) {
                AnchorRegistry.Anchor memory snap = registry.getAnchor(datasetId, commitId);
                recordedDigests.push(commitmentDigest);
                expectedSnapshots[commitmentDigest] = snap;
            }
        } catch {}
    }

    function actionReplayDuplicate(uint256 indexSeed, uint32 warpDelta) external {
        if (recordedDigests.length == 0) return;
        bytes32 digest = recordedDigests[indexSeed % recordedDigests.length];
        AnchorRegistry.Anchor memory snap = expectedSnapshots[digest];

        vm.warp(block.timestamp + uint256(bound(warpDelta, 1, 7200)));

        vm.prank(snap.publisher);
        registry.anchorVersion(
            snap.datasetId,
            snap.datasetCommitId,
            snap.parentCommitId,
            snap.manifestDigest,
            snap.merkleRoot,
            snap.commitmentDigest,
            snap.fileCount,
            snap.hashAlgorithmId,
            snap.manifestSchemaVersion,
            snap.merkleSchemaVersion,
            snap.canonicalizationSchemeId,
            snap.publisher
        );
    }

    function actionAttemptConflict(
        uint256 indexSeed,
        bytes32 altDigest,
        bytes32 altManifest
    ) external {
        if (recordedDigests.length == 0) return;
        bytes32 digest = recordedDigests[indexSeed % recordedDigests.length];
        AnchorRegistry.Anchor memory snap = expectedSnapshots[digest];
        if (altDigest == bytes32(0) || altDigest == digest) {
            altDigest = keccak256(abi.encodePacked(digest, uint256(1)));
        }
        if (altManifest == bytes32(0) || altManifest == snap.manifestDigest) {
            altManifest = keccak256(abi.encodePacked(snap.manifestDigest, uint256(1)));
        }

        // Attempt same commitmentDigest with mutated manifestDigest
        vm.prank(snap.publisher);
        try
            registry.anchorVersion(
                snap.datasetId,
                snap.datasetCommitId,
                snap.parentCommitId,
                altManifest,
                snap.merkleRoot,
                snap.commitmentDigest,
                snap.fileCount,
                snap.hashAlgorithmId,
                snap.manifestSchemaVersion,
                snap.merkleSchemaVersion,
                snap.canonicalizationSchemeId,
                snap.publisher
            )
        {} catch {}

        // Attempt same (datasetId, datasetCommitId) with a new commitmentDigest
        vm.prank(snap.publisher);
        try
            registry.anchorVersion(
                snap.datasetId,
                snap.datasetCommitId,
                snap.parentCommitId,
                altManifest,
                snap.merkleRoot,
                altDigest,
                snap.fileCount,
                snap.hashAlgorithmId,
                snap.manifestSchemaVersion,
                snap.merkleSchemaVersion,
                snap.canonicalizationSchemeId,
                snap.publisher
            )
        {} catch {}
    }

    function actionAttemptUnauthorized(uint256 indexSeed) external {
        if (recordedDigests.length == 0) return;
        bytes32 digest = recordedDigests[indexSeed % recordedDigests.length];
        AnchorRegistry.Anchor memory snap = expectedSnapshots[digest];

        vm.prank(unauthorizedCaller);
        try
            registry.anchorVersion(
                snap.datasetId,
                snap.datasetCommitId,
                snap.parentCommitId,
                snap.manifestDigest,
                snap.merkleRoot,
                snap.commitmentDigest,
                snap.fileCount,
                snap.hashAlgorithmId,
                snap.manifestSchemaVersion,
                snap.merkleSchemaVersion,
                snap.canonicalizationSchemeId,
                unauthorizedCaller
            )
        {} catch {}
    }

    function _digestExists(bytes32 digest) internal view returns (bool) {
        (, , , , , , , , , , , , , bool exists) = registry.anchorsByCommitment(digest);
        return exists;
    }
}

/// @title AnchorRegistryTest
/// @notice Full 14-test Foundry suite required by docs/contracts/contract-branches.md,
///         driven directly from ../../docs/fixtures/archive-v3/commitment-v3-test-vectors.json.
contract AnchorRegistryTest is Test {
    string internal constant VECTORS_PATH =
        "../../docs/fixtures/archive-v3/commitment-v3-test-vectors.json";
    string internal constant VECTORS_V4_PATH =
        "../../docs/fixtures/archive-v4/commitment-v4-test-vectors.json";

    struct VectorData {
        string id;
        bytes32 datasetId;
        bytes32 datasetCommitId;
        bytes32 parentCommitId;
        bytes32 manifestDigest;
        bytes32 merkleRoot;
        bytes32 commitmentDigest;
        uint64 fileCount;
        bytes32 hashAlgorithmId;
        uint16 manifestSchemaVersion;
        uint16 merkleSchemaVersion;
        bytes32 canonicalizationSchemeId;
        address commitmentPublisher;
        bytes canonicalJcsBytes;
    }

    AnchorRegistry internal registry;
    AnchorRegistryHandler internal handler;

    VectorData internal rootVec;
    VectorData internal childVec;
    VectorData internal restoreVec;

    address internal primaryPublisher;
    address internal secondPublisher;
    address internal attacker;
    bytes32 internal hashAlgorithmSha256;
    uint16 internal manifestSchemaV3;
    uint16 internal merkleSchemaV1;
    bytes32 internal canonicalizationRfc8785Jcs;

    function setUp() public {
        string memory json = vm.readFile(VECTORS_PATH);
        rootVec = _loadVector(json, 0);
        childVec = _loadVector(json, 1);
        restoreVec = _loadVector(json, 2);

        primaryPublisher = rootVec.commitmentPublisher;
        secondPublisher = address(0x2222222222222222222222222222222222222222);
        attacker = address(0xDeaD00000000000000000000000000000000BEEf);

        address[] memory publishers = new address[](2);
        publishers[0] = primaryPublisher;
        publishers[1] = secondPublisher;

        registry = new AnchorRegistry(publishers);
        hashAlgorithmSha256 = registry.HASH_ALGORITHM_SHA256();
        manifestSchemaV3 = registry.MANIFEST_SCHEMA_V3();
        merkleSchemaV1 = registry.MERKLE_SCHEMA_V1();
        canonicalizationRfc8785Jcs = registry.CANONICALIZATION_RFC8785_JCS();
        handler = new AnchorRegistryHandler(
            registry,
            primaryPublisher,
            secondPublisher,
            attacker
        );
        targetContract(address(handler));
    }

    // -------------------------------------------------------------------------
    // Fixture loader & RFC 8785 JCS SHA-256 preimage verification
    // -------------------------------------------------------------------------

    function _loadVector(
        string memory json,
        uint256 idx
    ) internal returns (VectorData memory v) {
        string memory base = string.concat(".vectors[", vm.toString(idx), "]");
        string memory enc = string.concat(base, ".chain_encoding");
        string memory obj = string.concat(base, ".commitment_object");

        v.id = vm.parseJsonString(json, string.concat(base, ".id"));
        v.datasetId = vm.parseJsonBytes32(json, string.concat(enc, ".datasetId"));
        v.datasetCommitId = vm.parseJsonBytes32(json, string.concat(enc, ".datasetCommitId"));
        v.parentCommitId = vm.parseJsonBytes32(json, string.concat(enc, ".parentCommitId"));
        v.manifestDigest = vm.parseJsonBytes32(json, string.concat(enc, ".manifestDigest"));
        v.merkleRoot = vm.parseJsonBytes32(json, string.concat(enc, ".merkleRoot"));
        v.commitmentDigest = vm.parseJsonBytes32(json, string.concat(enc, ".commitmentDigest"));
        v.fileCount = uint64(vm.parseJsonUint(json, string.concat(enc, ".fileCount")));
        v.hashAlgorithmId = vm.parseJsonBytes32(json, string.concat(enc, ".hashAlgorithmId"));
        v.manifestSchemaVersion = uint16(
            vm.parseJsonUint(json, string.concat(enc, ".manifestSchemaVersion"))
        );
        v.merkleSchemaVersion = uint16(
            vm.parseJsonUint(json, string.concat(enc, ".merkleSchemaVersion"))
        );
        v.canonicalizationSchemeId = vm.parseJsonBytes32(
            json,
            string.concat(enc, ".canonicalizationSchemeId")
        );
        v.commitmentPublisher = vm.parseJsonAddress(
            json,
            string.concat(enc, ".commitmentPublisher")
        );

        // Verify expected_commitment_digest hex matches chain_encoding.commitmentDigest
        string memory expectedHex = vm.parseJsonString(
            json,
            string.concat(base, ".expected_commitment_digest")
        );
        assertEq(
            vm.parseBytes32(string.concat("0x", expectedHex)),
            v.commitmentDigest,
            "expected_commitment_digest != chain_encoding.commitmentDigest"
        );

        _verifyAndBuildJcs(json, obj, v);
    }

    function _verifyAndBuildJcs(
        string memory json,
        string memory obj,
        VectorData memory v
    ) internal {
        string memory canonicalScheme = vm.parseJsonString(
            json,
            string.concat(obj, ".canonicalization_scheme")
        );
        string memory hashAlg = vm.parseJsonString(json, string.concat(obj, ".hash_algorithm"));
        uint256 fileCountObj = vm.parseJsonUint(json, string.concat(obj, ".file_count"));

        bytes memory part1 = bytes.concat(
            '{"canonicalization_scheme":"',
            bytes(canonicalScheme),
            '","dataset_commit_id":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".dataset_commit_id"))),
            '","dataset_id":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".dataset_id"))),
            '","file_count":',
            bytes(vm.toString(fileCountObj)),
            ',"hash_algorithm":"',
            bytes(hashAlg)
        );

        bytes memory part2 = bytes.concat(
            '","manifest_digest":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".manifest_digest"))),
            '","manifest_schema_version":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".manifest_schema_version"))),
            '","merkle_root":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".merkle_root"))),
            '","merkle_schema_version":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".merkle_schema_version")))
        );

        bytes memory parentJsonFragment = v.parentCommitId == bytes32(0)
            ? bytes("null")
            : bytes.concat(
                '"',
                bytes(vm.parseJsonString(json, string.concat(obj, ".parent_commit_id"))),
                '"'
            );

        bytes memory part3 = bytes.concat(
            '","parent_commit_id":',
            parentJsonFragment,
            ',"publisher":"',
            bytes(vm.parseJsonString(json, string.concat(obj, ".publisher"))),
            '"}'
        );

        v.canonicalJcsBytes = bytes.concat(part1, part2, part3);

        // Verify SHA-256(JCS bytes) matches expected_commitment_digest
        assertEq(
            sha256(v.canonicalJcsBytes),
            v.commitmentDigest,
            "sha256(JCS) mismatch against fixture expected_commitment_digest"
        );
        assertEq(keccak256(bytes(hashAlg)), v.hashAlgorithmId, "hashAlgorithmId mismatch");
        assertEq(
            keccak256(bytes(canonicalScheme)),
            v.canonicalizationSchemeId,
            "canonicalizationSchemeId mismatch"
        );
        assertEq(fileCountObj, uint256(v.fileCount), "fileCount mismatch");
    }

    function _callAnchor(address caller, VectorData memory v) internal {
        vm.prank(caller);
        registry.anchorVersion(
            v.datasetId,
            v.datasetCommitId,
            v.parentCommitId,
            v.manifestDigest,
            v.merkleRoot,
            v.commitmentDigest,
            v.fileCount,
            v.hashAlgorithmId,
            v.manifestSchemaVersion,
            v.merkleSchemaVersion,
            v.canonicalizationSchemeId,
            v.commitmentPublisher
        );
    }

    function _assertAnchorMatchesVector(
        AnchorRegistry.Anchor memory a,
        VectorData memory v,
        uint64 expectedTimestamp
    ) internal {
        assertEq(a.datasetId, v.datasetId, "datasetId");
        assertEq(a.datasetCommitId, v.datasetCommitId, "datasetCommitId");
        assertEq(a.parentCommitId, v.parentCommitId, "parentCommitId");
        assertEq(a.manifestDigest, v.manifestDigest, "manifestDigest");
        assertEq(a.merkleRoot, v.merkleRoot, "merkleRoot");
        assertEq(a.commitmentDigest, v.commitmentDigest, "commitmentDigest");
        assertEq(a.fileCount, v.fileCount, "fileCount");
        assertEq(a.hashAlgorithmId, v.hashAlgorithmId, "hashAlgorithmId");
        assertEq(a.manifestSchemaVersion, v.manifestSchemaVersion, "manifestSchemaVersion");
        assertEq(a.merkleSchemaVersion, v.merkleSchemaVersion, "merkleSchemaVersion");
        assertEq(
            a.canonicalizationSchemeId,
            v.canonicalizationSchemeId,
            "canonicalizationSchemeId"
        );
        assertEq(a.publisher, v.commitmentPublisher, "publisher");
        assertEq(a.anchoredAt, expectedTimestamp, "anchoredAt");
        assertTrue(a.exists, "exists");
    }

    function _assertAnchorsEqual(
        AnchorRegistry.Anchor memory actual,
        AnchorRegistry.Anchor memory expected
    ) internal {
        assertEq(actual.datasetId, expected.datasetId, "inv datasetId");
        assertEq(actual.datasetCommitId, expected.datasetCommitId, "inv datasetCommitId");
        assertEq(actual.parentCommitId, expected.parentCommitId, "inv parentCommitId");
        assertEq(actual.manifestDigest, expected.manifestDigest, "inv manifestDigest");
        assertEq(actual.merkleRoot, expected.merkleRoot, "inv merkleRoot");
        assertEq(actual.commitmentDigest, expected.commitmentDigest, "inv commitmentDigest");
        assertEq(actual.fileCount, expected.fileCount, "inv fileCount");
        assertEq(actual.hashAlgorithmId, expected.hashAlgorithmId, "inv hashAlgorithmId");
        assertEq(
            actual.manifestSchemaVersion,
            expected.manifestSchemaVersion,
            "inv manifestSchemaVersion"
        );
        assertEq(
            actual.merkleSchemaVersion,
            expected.merkleSchemaVersion,
            "inv merkleSchemaVersion"
        );
        assertEq(
            actual.canonicalizationSchemeId,
            expected.canonicalizationSchemeId,
            "inv canonicalizationSchemeId"
        );
        assertEq(actual.publisher, expected.publisher, "inv publisher");
        assertEq(actual.anchoredAt, expected.anchoredAt, "inv anchoredAt");
        assertEq(actual.exists, expected.exists, "inv exists");
    }

    function _getByCommitment(
        bytes32 digest
    ) internal view returns (AnchorRegistry.Anchor memory a) {
        (bool ok, bytes memory ret) = address(registry).staticcall(
            abi.encodeCall(registry.anchorsByCommitment, (digest))
        );
        require(ok, "anchorsByCommitment staticcall failed");
        a = abi.decode(ret, (AnchorRegistry.Anchor));
    }

    // -------------------------------------------------------------------------
    // 14 Required Foundry Test Cases (docs/contracts/contract-branches.md)
    // -------------------------------------------------------------------------

    /// 1. Empty array or array containing address(0) must revert InvalidPublisherConfig().
    function testConstructorRejectsEmptyOrZeroPublisher() public {
        address[] memory empty = new address[](0);
        vm.expectRevert(AnchorRegistry.InvalidPublisherConfig.selector);
        new AnchorRegistry(empty);

        address[] memory singleZero = new address[](1);
        singleZero[0] = address(0);
        vm.expectRevert(AnchorRegistry.InvalidPublisherConfig.selector);
        new AnchorRegistry(singleZero);

        address[] memory mixedZero = new address[](2);
        mixedZero[0] = primaryPublisher;
        mixedZero[1] = address(0);
        vm.expectRevert(AnchorRegistry.InvalidPublisherConfig.selector);
        new AnchorRegistry(mixedZero);

        assertTrue(registry.authorizedPublishers(primaryPublisher));
        assertTrue(registry.authorizedPublishers(secondPublisher));
        assertFalse(registry.authorizedPublishers(attacker));
    }

    /// 2. Unauthorized caller cannot squat a commit nor bypass check #0 on duplicate replay.
    function testUnauthorizedCallerCannotSquatCommit() public {
        VectorData memory squat = rootVec;
        squat.commitmentPublisher = attacker;

        vm.recordLogs();
        vm.expectRevert(
            abi.encodeWithSelector(AnchorRegistry.UnauthorizedPublisher.selector, attacker)
        );
        _callAnchor(attacker, squat);
        assertEq(vm.getRecordedLogs().length, 0, "unauthorized call must emit 0 logs");

        bytes32 bkey = keccak256(abi.encodePacked(rootVec.datasetId, rootVec.datasetCommitId));
        assertEq(registry.commitmentByDatasetCommit(bkey), bytes32(0));
        assertFalse(registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId).exists);

        // Authorized publisher can still anchor the same (datasetId, datasetCommitId)
        uint64 ts = 1_700_000_050;
        vm.warp(ts);
        _callAnchor(primaryPublisher, rootVec);
        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            ts
        );

        // Unauthorized caller replaying the already-anchored vector still hits UnauthorizedPublisher first
        vm.expectRevert(
            abi.encodeWithSelector(AnchorRegistry.UnauthorizedPublisher.selector, attacker)
        );
        _callAnchor(attacker, rootVec);

        vm.expectRevert(
            abi.encodeWithSelector(AnchorRegistry.UnauthorizedPublisher.selector, attacker)
        );
        _callAnchor(attacker, squat);
    }

    /// 3. Anchor root vector directly from frozen JSON fixture, asserting full event and both mappings.
    function testAnchorRootVector() public {
        assertEq(rootVec.id, "root");
        uint64 ts = 1_700_000_123;
        vm.warp(ts);

        vm.expectEmit(true, true, true, true, address(registry));
        emit AnchorRegistry.VersionAnchored(
            rootVec.datasetId,
            rootVec.datasetCommitId,
            rootVec.manifestDigest,
            rootVec.merkleRoot,
            rootVec.commitmentDigest,
            rootVec.fileCount,
            rootVec.commitmentPublisher,
            rootVec.manifestSchemaVersion,
            rootVec.merkleSchemaVersion,
            rootVec.canonicalizationSchemeId
        );

        _callAnchor(primaryPublisher, rootVec);

        bytes32 bkey = keccak256(abi.encodePacked(rootVec.datasetId, rootVec.datasetCommitId));
        assertEq(registry.commitmentByDatasetCommit(bkey), rootVec.commitmentDigest);
        _assertAnchorMatchesVector(_getByCommitment(rootVec.commitmentDigest), rootVec, ts);
        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            ts
        );
    }

    /// 4. Child vector succeeds even when parentCommitId was never anchored on-chain.
    function testAnchorChildWithoutAnchoredParent() public {
        assertEq(childVec.id, "child");
        assertTrue(childVec.parentCommitId != bytes32(0));
        assertFalse(registry.getAnchor(childVec.datasetId, childVec.parentCommitId).exists);

        uint64 ts = 1_700_000_200;
        vm.warp(ts);
        _callAnchor(primaryPublisher, childVec);

        AnchorRegistry.Anchor memory stored = registry.getAnchor(
            childVec.datasetId,
            childVec.datasetCommitId
        );
        _assertAnchorMatchesVector(stored, childVec, ts);
        assertEq(stored.parentCommitId, childVec.parentCommitId);
    }

    /// 5. Restore vector shares Merkle root with root vector yet anchors as a distinct commit.
    function testAnchorRestoreVector() public {
        assertEq(restoreVec.id, "restore");
        assertEq(restoreVec.merkleRoot, rootVec.merkleRoot, "restore merkleRoot must match root");
        assertTrue(restoreVec.manifestDigest != rootVec.manifestDigest);
        assertTrue(restoreVec.commitmentDigest != rootVec.commitmentDigest);
        assertEq(restoreVec.parentCommitId, childVec.datasetCommitId);

        vm.warp(1_700_000_301);
        _callAnchor(primaryPublisher, rootVec);
        vm.warp(1_700_000_302);
        _callAnchor(primaryPublisher, childVec);
        vm.warp(1_700_000_303);
        _callAnchor(primaryPublisher, restoreVec);

        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            1_700_000_301
        );
        _assertAnchorMatchesVector(
            registry.getAnchor(childVec.datasetId, childVec.datasetCommitId),
            childVec,
            1_700_000_302
        );
        _assertAnchorMatchesVector(
            registry.getAnchor(restoreVec.datasetId, restoreVec.datasetCommitId),
            restoreVec,
            1_700_000_303
        );
    }

    /// 6. Exact duplicate submission returns without side effects, emitting 0 events and preserving anchoredAt.
    function testDuplicateIsNoOp() public {
        uint64 firstTs = 1_700_000_400;
        vm.warp(firstTs);
        _callAnchor(primaryPublisher, rootVec);

        vm.warp(firstTs + 9_999);
        vm.recordLogs();
        _callAnchor(primaryPublisher, rootVec);
        Vm.Log[] memory logs = vm.getRecordedLogs();
        assertEq(logs.length, 0, "duplicate commitment must emit 0 events");

        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            firstTs
        );
        _assertAnchorMatchesVector(_getByCommitment(rootVec.commitmentDigest), rootVec, firstTs);
    }

    /// 7. Mutating any of the 11 non-digest parameters on an existing commitmentDigest must revert.
    function testDuplicateWithDifferentFieldReverts() public {
        uint64 firstTs = 1_700_000_500;
        vm.warp(firstTs);
        _callAnchor(primaryPublisher, rootVec);

        // (1) datasetId
        VectorData memory m = rootVec;
        m.datasetId = bytes32(uint256(rootVec.datasetId) + 1);
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (2) datasetCommitId
        m = rootVec;
        m.datasetCommitId = bytes32(uint256(rootVec.datasetCommitId) + 1);
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (3) parentCommitId
        m = rootVec;
        m.parentCommitId = bytes32(uint256(0x018f2b1c000070008000000000000099));
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (4) manifestDigest
        m = rootVec;
        m.manifestDigest = keccak256("mutated-manifest");
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (5) merkleRoot
        m = rootVec;
        m.merkleRoot = keccak256("mutated-merkle");
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (6) fileCount
        m = rootVec;
        m.fileCount = rootVec.fileCount + 1;
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, m);

        // (7) hashAlgorithmId -> rejected earlier by check #2 InvalidAnchorParameters()
        m = rootVec;
        m.hashAlgorithmId = keccak256("BLAKE3");
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, m);

        // (8) manifestSchemaVersion -> rejected earlier by check #2 InvalidAnchorParameters()
        m = rootVec;
        m.manifestSchemaVersion = 0x0200;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, m);

        // (9) merkleSchemaVersion -> rejected earlier by check #2 InvalidAnchorParameters()
        m = rootVec;
        m.merkleSchemaVersion = 0x0200;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, m);

        // (10) canonicalizationSchemeId -> rejected earlier by check #2 InvalidAnchorParameters()
        m = rootVec;
        m.canonicalizationSchemeId = keccak256("OTHER-JCS");
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, m);

        // (11a) commitmentPublisher mutated while caller stays primaryPublisher -> check #1 PublisherMismatch
        m = rootVec;
        m.commitmentPublisher = secondPublisher;
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.PublisherMismatch.selector,
                primaryPublisher,
                secondPublisher
            )
        );
        _callAnchor(primaryPublisher, m);

        // (11b) commitmentPublisher mutated AND called by secondPublisher -> passes #0/#1/#2, hits #3 CommitmentPayloadMismatch
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(secondPublisher, m);

        // Stored anchor must remain completely untouched
        _assertAnchorMatchesVector(_getByCommitment(rootVec.commitmentDigest), rootVec, firstTs);
    }

    /// 8. Another authorized publisher replaying an existing vector hits PublisherMismatch before duplicate no-op.
    function testPublisherMismatchBeforeDuplicate() public {
        _callAnchor(primaryPublisher, rootVec);

        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.PublisherMismatch.selector,
                secondPublisher,
                primaryPublisher
            )
        );
        _callAnchor(secondPublisher, rootVec);
    }

    /// 9. Second distinct commitmentDigest for the same (datasetId, datasetCommitId) reverts CommitAlreadyAnchored.
    function testSecondCommitmentForSameCommit() public {
        uint64 firstTs = 1_700_000_600;
        vm.warp(firstTs);
        _callAnchor(primaryPublisher, rootVec);

        VectorData memory second = rootVec;
        second.manifestDigest = keccak256("alternate-manifest");
        second.commitmentDigest = keccak256("alternate-commitment");

        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitAlreadyAnchored.selector,
                rootVec.datasetId,
                rootVec.datasetCommitId,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, second);

        // Original anchor preserved; rejected digest must not occupy anchorsByCommitment
        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            firstTs
        );
        assertFalse(_getByCommitment(second.commitmentDigest).exists);
    }

    /// 10. Identical commit UUID in a different dataset uses a distinct business key and succeeds.
    function testSameCommitUuidDifferentDataset() public {
        uint64 ts1 = 1_700_000_701;
        vm.warp(ts1);
        _callAnchor(primaryPublisher, rootVec);

        VectorData memory otherDataset = rootVec;
        otherDataset.datasetId = bytes32(uint256(0x018f2b1c000070008000000000000002));
        otherDataset.commitmentDigest = keccak256("other-dataset-commitment");

        uint64 ts2 = 1_700_000_702;
        vm.warp(ts2);
        _callAnchor(primaryPublisher, otherDataset);

        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            ts1
        );
        _assertAnchorMatchesVector(
            registry.getAnchor(otherDataset.datasetId, otherDataset.datasetCommitId),
            otherDataset,
            ts2
        );
    }

    /// 11. Reusing an already-anchored commitmentDigest across a different dataset reverts CommitmentPayloadMismatch.
    function testReusedDigestDifferentDataset() public {
        uint64 firstTs = 1_700_000_800;
        vm.warp(firstTs);
        _callAnchor(primaryPublisher, rootVec);

        VectorData memory crossDataset = rootVec;
        crossDataset.datasetId = bytes32(uint256(0x018f2b1c000070008000000000000002));
        crossDataset.datasetCommitId = bytes32(uint256(0x018f2b1c0000700080000000000000d9));

        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitmentPayloadMismatch.selector,
                rootVec.commitmentDigest
            )
        );
        _callAnchor(primaryPublisher, crossDataset);

        _assertAnchorMatchesVector(
            registry.getAnchor(rootVec.datasetId, rootVec.datasetCommitId),
            rootVec,
            firstTs
        );
        assertFalse(
            registry.getAnchor(crossDataset.datasetId, crossDataset.datasetCommitId).exists
        );
    }

    /// 12. All invalid parameter classes are rejected; valid empty root (fileCount = 0) and max safe fileCount pass.
    function testInvalidParameters() public {
        VectorData memory bad;

        // Zero datasetId
        bad = rootVec;
        bad.datasetId = bytes32(0);
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Zero datasetCommitId
        bad = rootVec;
        bad.datasetCommitId = bytes32(0);
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Zero commitmentDigest
        bad = rootVec;
        bad.commitmentDigest = bytes32(0);
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Zero manifestDigest
        bad = rootVec;
        bad.manifestDigest = bytes32(0);
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Zero merkleRoot
        bad = rootVec;
        bad.merkleRoot = bytes32(0);
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Non-zero high 16 bytes in datasetId
        bad = rootVec;
        bad.datasetId = bytes32(uint256(rootVec.datasetId) | (uint256(1) << 128));
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Non-zero high 16 bytes in datasetCommitId
        bad = rootVec;
        bad.datasetCommitId = bytes32(uint256(rootVec.datasetCommitId) | (uint256(1) << 255));
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Non-zero high 16 bytes in parentCommitId
        bad = childVec;
        bad.parentCommitId = bytes32(uint256(childVec.parentCommitId) | (uint256(1) << 128));
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // parentCommitId == datasetCommitId
        bad = childVec;
        bad.parentCommitId = bad.datasetCommitId;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Unsupported hashAlgorithmId
        bad = rootVec;
        bad.hashAlgorithmId = keccak256("SHA-512");
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Unsupported canonicalizationSchemeId
        bad = rootVec;
        bad.canonicalizationSchemeId = keccak256("JSON");
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Unsupported manifestSchemaVersion
        bad = rootVec;
        bad.manifestSchemaVersion = 0x0100;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Unsupported merkleSchemaVersion
        bad = rootVec;
        bad.merkleSchemaVersion = 0x0300;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // fileCount > 2^53 - 1
        bad = rootVec;
        bad.fileCount = registry.MAX_SAFE_FILE_COUNT() + 1;
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, bad);

        // Valid empty root (fileCount = 0, parentCommitId = 0) MUST succeed
        VectorData memory emptyRoot = rootVec;
        emptyRoot.datasetCommitId = bytes32(uint256(0x018f2b1c0000700080000000000000e0));
        emptyRoot.parentCommitId = bytes32(0);
        emptyRoot.fileCount = 0;
        emptyRoot.commitmentDigest = keccak256("empty-root-commitment");
        uint64 tsEmpty = 1_700_000_901;
        vm.warp(tsEmpty);
        _callAnchor(primaryPublisher, emptyRoot);
        _assertAnchorMatchesVector(
            registry.getAnchor(emptyRoot.datasetId, emptyRoot.datasetCommitId),
            emptyRoot,
            tsEmpty
        );

        // Valid boundary fileCount == 2^53 - 1 MUST succeed
        VectorData memory maxSafe = rootVec;
        maxSafe.datasetCommitId = bytes32(uint256(0x018f2b1c0000700080000000000000e1));
        maxSafe.fileCount = registry.MAX_SAFE_FILE_COUNT();
        maxSafe.commitmentDigest = keccak256("max-safe-count-commitment");
        uint64 tsMax = 1_700_000_902;
        vm.warp(tsMax);
        _callAnchor(primaryPublisher, maxSafe);
        _assertAnchorMatchesVector(
            registry.getAnchor(maxSafe.datasetId, maxSafe.datasetCommitId),
            maxSafe,
            tsMax
        );
    }

    /// 13. Fuzz: at most one commitmentDigest per (datasetId, datasetCommitId); duplicate replay never emits extra anchor.
    function testFuzzSingleLogicalAnchor(
        uint128 rawDatasetId,
        uint128 rawCommitId,
        bytes32 manifestA,
        bytes32 manifestB,
        bytes32 merkleA,
        bytes32 merkleB,
        bytes32 digestA,
        bytes32 digestB,
        uint64 fileCountA,
        uint64 fileCountB
    ) public {
        bytes32 datasetId = bytes32(uint256(bound(rawDatasetId, 1, type(uint128).max)));
        bytes32 commitId = bytes32(uint256(bound(rawCommitId, 1, type(uint128).max)));
        vm.assume(manifestA != bytes32(0) && manifestB != bytes32(0));
        vm.assume(merkleA != bytes32(0) && merkleB != bytes32(0));
        vm.assume(digestA != bytes32(0) && digestB != bytes32(0));
        vm.assume(digestA != digestB);
        fileCountA = uint64(bound(fileCountA, 0, registry.MAX_SAFE_FILE_COUNT()));
        fileCountB = uint64(bound(fileCountB, 0, registry.MAX_SAFE_FILE_COUNT()));

        uint256 anchorEvents = 0;

        // First anchor succeeds and emits 1 event
        vm.recordLogs();
        vm.prank(primaryPublisher);
        registry.anchorVersion(
            datasetId,
            commitId,
            bytes32(0),
            manifestA,
            merkleA,
            digestA,
            fileCountA,
            hashAlgorithmSha256,
            manifestSchemaV3,
            merkleSchemaV1,
            canonicalizationRfc8785Jcs,
            primaryPublisher
        );
        anchorEvents += vm.getRecordedLogs().length;
        assertEq(anchorEvents, 1);

        // Exact duplicate replay succeeds with 0 additional events
        vm.recordLogs();
        vm.prank(primaryPublisher);
        registry.anchorVersion(
            datasetId,
            commitId,
            bytes32(0),
            manifestA,
            merkleA,
            digestA,
            fileCountA,
            hashAlgorithmSha256,
            manifestSchemaV3,
            merkleSchemaV1,
            canonicalizationRfc8785Jcs,
            primaryPublisher
        );
        anchorEvents += vm.getRecordedLogs().length;
        assertEq(anchorEvents, 1, "duplicate replay must not increment anchor count");

        // Second distinct commitmentDigest for same (datasetId, commitId) reverts
        vm.expectRevert(
            abi.encodeWithSelector(
                AnchorRegistry.CommitAlreadyAnchored.selector,
                datasetId,
                commitId,
                digestA
            )
        );
        vm.prank(primaryPublisher);
        registry.anchorVersion(
            datasetId,
            commitId,
            bytes32(0),
            manifestB,
            merkleB,
            digestB,
            fileCountB,
            hashAlgorithmSha256,
            manifestSchemaV3,
            merkleSchemaV1,
            canonicalizationRfc8785Jcs,
            primaryPublisher
        );

        assertEq(registry.getAnchor(datasetId, commitId).commitmentDigest, digestA);
        assertFalse(_getByCommitment(digestB).exists);
    }

    /// 14. Stateful invariant: every written Anchor remains byte-for-byte identical to its initial snapshot.
    function invariantAnchorsNeverMutate() public {
        uint256 count = handler.recordedCount();
        for (uint256 i = 0; i < count; ++i) {
            bytes32 digest = handler.recordedDigestAt(i);
            AnchorRegistry.Anchor memory expected = handler.expectedSnapshot(digest);
            AnchorRegistry.Anchor memory byDigest = _getByCommitment(digest);
            AnchorRegistry.Anchor memory byBusinessKey = registry.getAnchor(
                expected.datasetId,
                expected.datasetCommitId
            );

            _assertAnchorsEqual(byDigest, expected);
            _assertAnchorsEqual(byBusinessKey, expected);
        }
    }

    /// 15. D-091 Manifest v4 (0x0400) + Merkle v2 (0x0200) vectors & mismatched pair rejection.
    function testAnchorV4MerkleV2VectorsAndSchemaPairValidation() public {
        string memory jsonV4 = vm.readFile(VECTORS_V4_PATH);
        VectorData memory v4Root = _loadVector(jsonV4, 0);
        VectorData memory v4Child = _loadVector(jsonV4, 1);
        VectorData memory v4Del = _loadVector(jsonV4, 2);
        VectorData memory v4Restore = _loadVector(jsonV4, 3);

        assertEq(v4Root.manifestSchemaVersion, registry.MANIFEST_SCHEMA_V4());
        assertEq(v4Root.merkleSchemaVersion, registry.MERKLE_SCHEMA_V2());
        assertEq(v4Restore.merkleRoot, v4Root.merkleRoot, "v4 restore preserves Merkle v2 root");
        assertTrue(v4Restore.manifestDigest != v4Root.manifestDigest, "v4 restore recomputes manifestDigest");

        uint64 ts1 = 1_700_004_001;
        vm.warp(ts1);
        _callAnchor(primaryPublisher, v4Root);
        _assertAnchorMatchesVector(registry.getAnchor(v4Root.datasetId, v4Root.datasetCommitId), v4Root, ts1);

        uint64 ts2 = 1_700_004_002;
        vm.warp(ts2);
        _callAnchor(primaryPublisher, v4Child);
        _assertAnchorMatchesVector(registry.getAnchor(v4Child.datasetId, v4Child.datasetCommitId), v4Child, ts2);

        uint64 ts3 = 1_700_004_003;
        vm.warp(ts3);
        _callAnchor(primaryPublisher, v4Del);
        _assertAnchorMatchesVector(registry.getAnchor(v4Del.datasetId, v4Del.datasetCommitId), v4Del, ts3);

        uint64 ts4 = 1_700_004_004;
        vm.warp(ts4);
        _callAnchor(primaryPublisher, v4Restore);
        _assertAnchorMatchesVector(registry.getAnchor(v4Restore.datasetId, v4Restore.datasetCommitId), v4Restore, ts4);

        // Mismatched pairs (V4+M1 and V3+M2) must revert InvalidAnchorParameters
        VectorData memory badPair1 = v4Root;
        badPair1.datasetCommitId = bytes32(uint256(0x018f2b1c000070008000000000000491));
        badPair1.commitmentDigest = keccak256("bad-pair-v4-m1");
        badPair1.merkleSchemaVersion = registry.MERKLE_SCHEMA_V1();
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, badPair1);

        VectorData memory badPair2 = v4Root;
        badPair2.datasetCommitId = bytes32(uint256(0x018f2b1c000070008000000000000492));
        badPair2.commitmentDigest = keccak256("bad-pair-v3-m2");
        badPair2.manifestSchemaVersion = registry.MANIFEST_SCHEMA_V3();
        badPair2.merkleSchemaVersion = registry.MERKLE_SCHEMA_V2();
        vm.expectRevert(AnchorRegistry.InvalidAnchorParameters.selector);
        _callAnchor(primaryPublisher, badPair2);
    }
}
