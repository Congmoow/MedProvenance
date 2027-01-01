-- Institutional Wallet Signer Local Transaction Log Schema (SQLite 3 WAL)
-- Authoritative specification: docs/contracts/signing-service-contract.md
--
-- Requirements enforced here:
-- 1. Persistent volume with WAL journal mode and synchronous=FULL commits.
-- 2. Minimum tables:
--    - wallet(chain_id, address, next_nonce)
--    - anchor_fence(anchor_id, generation, closed_at)
--    - attempt(anchor_id, number, ref, network, address, nonce, context_digest,
--              unsigned_tx_digest, state, sealed_raw_tx, tx_hash)
-- 3. Mandatory unique keys on attempt:
--    - (anchor_id, number)
--    - (ref)
--    - (chain_id, address, nonce)
-- 4. Wallet rotation distinguishes wallets by real lowercase 0x address.
-- 5. Single active writer per wallet; recover log before serving requests.

PRAGMA journal_mode = WAL;
PRAGMA synchronous = FULL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS wallet (
    chain_id   TEXT    NOT NULL CHECK (length(chain_id) > 0),
    address    TEXT    NOT NULL CHECK (
        length(address) = 42
        AND substr(address, 1, 2) = '0x'
        AND address = lower(address)
        AND address <> '0x0000000000000000000000000000000000000000'
    ),
    key_id     TEXT    NOT NULL CHECK (length(key_id) > 0),
    next_nonce INTEGER NOT NULL CHECK (next_nonce >= 0),
    updated_at TEXT    NOT NULL,
    PRIMARY KEY (chain_id, address),
    UNIQUE (chain_id, key_id)
);

CREATE TABLE IF NOT EXISTS anchor_fence (
    anchor_id  TEXT    PRIMARY KEY CHECK (length(anchor_id) = 36),
    generation INTEGER NOT NULL CHECK (generation >= 1),
    closed_at  TEXT,
    reason     TEXT,
    updated_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS attempt (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    anchor_id          TEXT    NOT NULL CHECK (length(anchor_id) = 36),
    number             INTEGER NOT NULL CHECK (number >= 1),
    ref                TEXT    NOT NULL UNIQUE CHECK (length(ref) > 0),
    network            TEXT    NOT NULL CHECK (length(network) > 0),
    chain_id           TEXT    NOT NULL CHECK (chain_id = network),
    address            TEXT    NOT NULL CHECK (
        length(address) = 42
        AND substr(address, 1, 2) = '0x'
        AND address = lower(address)
    ),
    nonce              INTEGER NOT NULL CHECK (nonce >= 0),
    context_digest     TEXT    NOT NULL CHECK (
        length(context_digest) = 64
        AND context_digest = lower(context_digest)
    ),
    unsigned_tx_digest TEXT CHECK (
        unsigned_tx_digest IS NULL
        OR (length(unsigned_tx_digest) = 64 AND unsigned_tx_digest = lower(unsigned_tx_digest))
    ),
    state              TEXT    NOT NULL CHECK (
        state IN (
            'RESERVED',
            'PREPARED',
            'SIGNING',
            'SIGNED',
            'BROADCASTED',
            'CONFIRMED',
            'REVERTED',
            'UNKNOWN',
            'FENCED_UNUSED'
        )
    ),
    sealed_raw_tx      BLOB,
    tx_hash            TEXT CHECK (
        tx_hash IS NULL
        OR (length(tx_hash) = 66 AND substr(tx_hash, 1, 2) = '0x' AND tx_hash = lower(tx_hash))
    ),
    created_at         TEXT    NOT NULL,
    updated_at         TEXT    NOT NULL,
    UNIQUE (anchor_id, number),
    UNIQUE (chain_id, address, nonce),
    FOREIGN KEY (chain_id, address) REFERENCES wallet (chain_id, address) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_attempt_anchor_state ON attempt (anchor_id, state);
CREATE INDEX IF NOT EXISTS idx_attempt_tx_hash ON attempt (tx_hash) WHERE tx_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_attempt_wallet_nonce ON attempt (chain_id, address, nonce);

-- 仅用于隔离测试链。原尝试保持无交易哈希，维护交易及其确认凭据单独留存。
CREATE TABLE IF NOT EXISTS nonce_recovery (
    attempt_ref TEXT PRIMARY KEY NOT NULL REFERENCES attempt(ref) ON DELETE RESTRICT,
    fence_generation INTEGER NOT NULL CHECK (fence_generation >= 1),
    tx_hash TEXT NOT NULL UNIQUE CHECK (length(tx_hash) = 66 AND substr(tx_hash,1,2) = '0x'),
    sealed_raw_tx BLOB NOT NULL CHECK (length(sealed_raw_tx) > 28),
    created_at TEXT NOT NULL,
    confirmed_block INTEGER,
    block_hash TEXT,
    confirmed_at TEXT,
    CHECK ((confirmed_block IS NULL AND block_hash IS NULL AND confirmed_at IS NULL) OR
           (confirmed_block IS NOT NULL AND confirmed_block >= 0 AND block_hash IS NOT NULL
            AND length(block_hash) = 66 AND confirmed_at IS NOT NULL))
);
