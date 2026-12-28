// SPDX-License-Identifier: Apache-2.0
pragma solidity ^0.8.24;

/// @title AnchorRegistry
/// @notice Immutable on-chain anchor registry for medical imaging dataset releases.
/// @dev Implements docs/02-system-overall-design.md §9.2,
///      docs/03-data-model-and-version-specification.md §9, and
///      docs/contracts/contract-branches.md.
///      - No upgrade proxy; authorized publisher allowlist is pinned in the constructor.
///      - Off-chain ReleaseCommitment digest is SHA-256(RFC8785-JCS(commitment_object));
///        independent verifiers MUST recompute JCS and SHA-256 off-chain.
contract AnchorRegistry {
    /// @notice Maximum IEEE-754 safe integer (2^53 - 1), aligned with off-chain JCS bounds.
    uint64 public constant MAX_SAFE_FILE_COUNT = 9_007_199_254_740_991;

    /// @notice Frozen protocol identifiers and schema version encodings.
    bytes32 public constant HASH_ALGORITHM_SHA256 = keccak256("SHA-256");
    bytes32 public constant CANONICALIZATION_RFC8785_JCS = keccak256("RFC8785-JCS");
    uint16 public constant MANIFEST_SCHEMA_V3 = 0x0300; // "3.0" -> 768 (flat baseline)
    uint16 public constant MERKLE_SCHEMA_V1 = 0x0100;   // "1.0" -> 256 (flat baseline)
    uint16 public constant MANIFEST_SCHEMA_V4 = 0x0400; // "4.0" -> 1024 (D-091 case-sharded)
    uint16 public constant MERKLE_SCHEMA_V2 = 0x0200;   // "2.0" -> 512  (D-091 hierarchical)

    /// @dev Mask covering the high 16 bytes of a left-zero-padded UUID bytes32 value.
    bytes32 private constant UUID_HIGH_16_MASK =
        0xffffffffffffffffffffffffffffffff00000000000000000000000000000000;

    /// @notice Emitted once when a new ReleaseCommitment is anchored on-chain.
    event VersionAnchored(
        bytes32 indexed datasetId,
        bytes32 indexed datasetCommitId,
        bytes32 manifestDigest,
        bytes32 merkleRoot,
        bytes32 commitmentDigest,
        uint64 fileCount,
        address indexed publisher,
        uint16 manifestSchemaVersion,
        uint16 merkleSchemaVersion,
        bytes32 canonicalizationSchemeId
    );

    /// @notice Custom errors matching docs/contracts/contract-branches.md.
    error InvalidPublisherConfig();
    error UnauthorizedPublisher(address caller);
    error PublisherMismatch(address caller, address declared);
    error InvalidAnchorParameters();
    error CommitmentPayloadMismatch(bytes32 digest);
    error CommitAlreadyAnchored(bytes32 datasetId, bytes32 commitId, bytes32 existing);

    /// @notice Immutable on-chain anchor record (exact field layout from 02 §9.2).
    struct Anchor {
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
        address publisher;
        uint64 anchoredAt;
        bool exists;
    }

    /// @dev Internal memory bundle to avoid EVM stack-too-deep without requiring via-ir.
    struct AnchorInput {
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
    }

    /// @notice Constructor-pinned institutional publisher allowlist (no on-chain mutation).
    mapping(address => bool) public authorizedPublishers;

    /// @notice Idempotency lookup: commitmentDigest => Anchor.
    mapping(bytes32 => Anchor) public anchorsByCommitment;

    /// @notice Business-key lookup: keccak256(abi.encodePacked(datasetId, datasetCommitId)) => commitmentDigest.
    mapping(bytes32 => bytes32) public commitmentByDatasetCommit;

    /// @notice Deploys the registry with an immutable non-empty allowlist of authorized publishers.
    /// @param initialPublishers Non-empty list of non-zero institutional publisher addresses
    ///        aligned with the deployment's trust-root.json.
    constructor(address[] memory initialPublishers) {
        uint256 len = initialPublishers.length;
        if (len == 0) {
            revert InvalidPublisherConfig();
        }
        for (uint256 i = 0; i < len; ) {
            address pub = initialPublishers[i];
            if (pub == address(0)) {
                revert InvalidPublisherConfig();
            }
            authorizedPublishers[pub] = true;
            unchecked {
                ++i;
            }
        }
    }

    /// @notice Anchors a dataset commit release commitment on-chain.
    /// @dev Strict validation order:
    ///      0. authorizedPublishers[msg.sender] -> UnauthorizedPublisher
    ///      1. commitmentPublisher == msg.sender -> PublisherMismatch
    ///      2. Frozen parameter & encoding bounds -> InvalidAnchorParameters
    ///      3. Duplicate commitmentDigest full 12-field check -> no-op or CommitmentPayloadMismatch
    ///      4. Business-key uniqueness -> CommitAlreadyAnchored
    ///      5. Persist immutable Anchor + business key and emit VersionAnchored(publisher = msg.sender)
    function anchorVersion(
        bytes32 datasetId,
        bytes32 datasetCommitId,
        bytes32 parentCommitId,
        bytes32 manifestDigest,
        bytes32 merkleRoot,
        bytes32 commitmentDigest,
        uint64 fileCount,
        bytes32 hashAlgorithmId,
        uint16 manifestSchemaVersion,
        uint16 merkleSchemaVersion,
        bytes32 canonicalizationSchemeId,
        address commitmentPublisher
    ) external {
        AnchorInput memory input;
        input.datasetId = datasetId;
        input.datasetCommitId = datasetCommitId;
        input.parentCommitId = parentCommitId;
        input.manifestDigest = manifestDigest;
        input.merkleRoot = merkleRoot;
        input.commitmentDigest = commitmentDigest;
        input.fileCount = fileCount;
        input.hashAlgorithmId = hashAlgorithmId;
        input.manifestSchemaVersion = manifestSchemaVersion;
        input.merkleSchemaVersion = merkleSchemaVersion;
        input.canonicalizationSchemeId = canonicalizationSchemeId;
        input.commitmentPublisher = commitmentPublisher;

        _anchorVersion(input);
    }

    /// @notice Queries the anchored record by (datasetId, datasetCommitId).
    /// @return anchor Anchor struct (`exists == false` if not yet anchored).
    function getAnchor(
        bytes32 datasetId,
        bytes32 datasetCommitId
    ) external view returns (Anchor memory anchor) {
        bytes32 businessKey = keccak256(abi.encodePacked(datasetId, datasetCommitId));
        bytes32 commitmentDigest = commitmentByDatasetCommit[businessKey];
        if (commitmentDigest == bytes32(0)) {
            return anchor;
        }
        return anchorsByCommitment[commitmentDigest];
    }

    function _anchorVersion(AnchorInput memory p) internal {
        // 0. Constructor-pinned allowlist check (runs before PublisherMismatch & idempotency)
        if (!authorizedPublishers[msg.sender]) {
            revert UnauthorizedPublisher(msg.sender);
        }

        // 1. Sender must equal declared commitmentPublisher (even on duplicate replay)
        if (p.commitmentPublisher != msg.sender) {
            revert PublisherMismatch(msg.sender, p.commitmentPublisher);
        }

        // 2. Non-zero identifiers/digests, left-zero-padded UUID bounds, safe fileCount, frozen protocol versions
        if (
            p.datasetId == bytes32(0) ||
            p.datasetCommitId == bytes32(0) ||
            p.commitmentDigest == bytes32(0) ||
            p.manifestDigest == bytes32(0) ||
            p.merkleRoot == bytes32(0) ||
            (p.datasetId & UUID_HIGH_16_MASK) != bytes32(0) ||
            (p.datasetCommitId & UUID_HIGH_16_MASK) != bytes32(0) ||
            (p.parentCommitId & UUID_HIGH_16_MASK) != bytes32(0) ||
            p.parentCommitId == p.datasetCommitId ||
            p.fileCount > MAX_SAFE_FILE_COUNT ||
            p.hashAlgorithmId != HASH_ALGORITHM_SHA256 ||
            p.canonicalizationSchemeId != CANONICALIZATION_RFC8785_JCS ||
            !(
                (p.manifestSchemaVersion == MANIFEST_SCHEMA_V4 &&
                    p.merkleSchemaVersion == MERKLE_SCHEMA_V2) ||
                (p.manifestSchemaVersion == MANIFEST_SCHEMA_V3 &&
                    p.merkleSchemaVersion == MERKLE_SCHEMA_V1)
            )
        ) {
            revert InvalidAnchorParameters();
        }

        // 3. Idempotent duplicate check across ALL 12 call fields
        Anchor storage existing = anchorsByCommitment[p.commitmentDigest];
        if (existing.exists) {
            if (_matchesExisting(existing, p)) {
                return;
            }
            revert CommitmentPayloadMismatch(p.commitmentDigest);
        }

        // 4. Business key uniqueness: one (datasetId, datasetCommitId) cannot anchor a second commitment
        bytes32 businessKey = keccak256(abi.encodePacked(p.datasetId, p.datasetCommitId));
        bytes32 existingCommitment = commitmentByDatasetCommit[businessKey];
        if (existingCommitment != bytes32(0)) {
            revert CommitAlreadyAnchored(p.datasetId, p.datasetCommitId, existingCommitment);
        }

        // 5. Persist immutable Anchor and emit VersionAnchored with msg.sender as authoritative publisher
        anchorsByCommitment[p.commitmentDigest] = Anchor({
            datasetId: p.datasetId,
            datasetCommitId: p.datasetCommitId,
            parentCommitId: p.parentCommitId,
            manifestDigest: p.manifestDigest,
            merkleRoot: p.merkleRoot,
            commitmentDigest: p.commitmentDigest,
            fileCount: p.fileCount,
            hashAlgorithmId: p.hashAlgorithmId,
            manifestSchemaVersion: p.manifestSchemaVersion,
            merkleSchemaVersion: p.merkleSchemaVersion,
            canonicalizationSchemeId: p.canonicalizationSchemeId,
            publisher: msg.sender,
            anchoredAt: uint64(block.timestamp),
            exists: true
        });
        commitmentByDatasetCommit[businessKey] = p.commitmentDigest;

        emit VersionAnchored(
            p.datasetId,
            p.datasetCommitId,
            p.manifestDigest,
            p.merkleRoot,
            p.commitmentDigest,
            p.fileCount,
            msg.sender,
            p.manifestSchemaVersion,
            p.merkleSchemaVersion,
            p.canonicalizationSchemeId
        );
    }

    function _matchesExisting(
        Anchor storage existing,
        AnchorInput memory p
    ) internal view returns (bool) {
        return (
            existing.datasetId == p.datasetId &&
            existing.datasetCommitId == p.datasetCommitId &&
            existing.parentCommitId == p.parentCommitId &&
            existing.manifestDigest == p.manifestDigest &&
            existing.merkleRoot == p.merkleRoot &&
            existing.commitmentDigest == p.commitmentDigest &&
            existing.fileCount == p.fileCount &&
            existing.hashAlgorithmId == p.hashAlgorithmId &&
            existing.manifestSchemaVersion == p.manifestSchemaVersion &&
            existing.merkleSchemaVersion == p.merkleSchemaVersion &&
            existing.canonicalizationSchemeId == p.canonicalizationSchemeId &&
            existing.publisher == p.commitmentPublisher
        );
    }
}
