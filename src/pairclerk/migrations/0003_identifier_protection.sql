-- Non-destructive. This migration does not UPDATE or DELETE existing person rows.
-- Databases and backups created before this migration may already contain
-- plaintext identifiers inside person_version JSON. Those copies stay sensitive
-- until an operator runs an explicit re-encryption. Nothing here rewrites them.
CREATE TABLE identifier_protection (
    id BIGSERIAL PRIMARY KEY,
    tenant TEXT NOT NULL,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    version BIGINT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('raw_identifier', 'comparison_key')),
    alg TEXT NOT NULL,
    key_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    aad_scope TEXT NOT NULL,
    equality_index TEXT,
    type_code TEXT,
    value_form TEXT,
    quality_state TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (tenant, source, external_id)
        REFERENCES person_record (tenant, source, external_id)
);
