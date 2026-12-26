-- PostgreSQL 15+. Synthetic tenant-scoped experiment only.
CREATE TABLE identity_cluster (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active' CHECK (state IN ('active','merged')),
    version BIGINT NOT NULL DEFAULT 0 CHECK (version >= 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant,id)
);
CREATE TABLE person_record (
    tenant TEXT NOT NULL, source TEXT NOT NULL, external_id TEXT NOT NULL,
    cluster_id BIGINT NOT NULL, current_version BIGINT NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant,source,external_id),
    FOREIGN KEY (tenant,cluster_id) REFERENCES identity_cluster(tenant,id)
);
CREATE TABLE person_version (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, source TEXT NOT NULL,
    external_id TEXT NOT NULL, version BIGINT NOT NULL,
    raw_payload JSONB NOT NULL, normalized_payload JSONB NOT NULL,
    normalization_version TEXT NOT NULL, raw_digest TEXT NOT NULL,
    FOREIGN KEY (tenant,source,external_id) REFERENCES person_record(tenant,source,external_id),
    UNIQUE (tenant,source,external_id,version)
);
-- Each row is the exact observed string and its source; history is never overwritten.
CREATE TABLE person_name_observation (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, source TEXT NOT NULL,
    external_id TEXT NOT NULL, sequence BIGINT NOT NULL,
    use TEXT, family TEXT, text TEXT NOT NULL, given JSONB NOT NULL,
    provenance TEXT NOT NULL, period_start DATE, period_end DATE, source_digest TEXT NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (tenant,source,external_id) REFERENCES person_record(tenant,source,external_id),
    UNIQUE (tenant,source,external_id,sequence)
);
CREATE TABLE cluster_membership (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, cluster_id BIGINT NOT NULL,
    source TEXT NOT NULL, external_id TEXT NOT NULL,
    effective BOOLEAN NOT NULL DEFAULT TRUE,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (tenant,cluster_id) REFERENCES identity_cluster(tenant,id),
    FOREIGN KEY (tenant,source,external_id) REFERENCES person_record(tenant,source,external_id)
);
CREATE INDEX cluster_membership_effective_record ON cluster_membership(tenant,source,external_id) WHERE effective;
CREATE TABLE match_run (
    id UUID PRIMARY KEY, tenant TEXT NOT NULL, algorithm_version TEXT NOT NULL,
    normalization_version TEXT NOT NULL, configuration JSONB NOT NULL,
    candidate_count INTEGER NOT NULL CHECK (candidate_count >= 0),
    auto_linked_count INTEGER NOT NULL DEFAULT 0 CHECK (auto_linked_count = 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant,id)
);
CREATE TABLE candidate_pair (
    id BIGSERIAL PRIMARY KEY, run_id UUID NOT NULL, tenant TEXT NOT NULL,
    left_external_id TEXT NOT NULL, right_external_id TEXT NOT NULL,
    left_source TEXT NOT NULL, right_source TEXT NOT NULL,
    blocking_passes JSONB NOT NULL, raw_score DOUBLE PRECISION NOT NULL,
    algorithm_version TEXT NOT NULL, per_field_contributions JSONB NOT NULL,
    proposed_decision TEXT NOT NULL,
    automatic_linking_enabled BOOLEAN NOT NULL DEFAULT FALSE CHECK (automatic_linking_enabled = FALSE),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (tenant,id),
    UNIQUE (run_id,tenant,left_external_id,right_external_id,left_source,right_source),
    FOREIGN KEY (run_id,tenant) REFERENCES match_run(id,tenant)
);
CREATE TABLE review_task (
    id BIGSERIAL PRIMARY KEY, candidate_id BIGINT UNIQUE NOT NULL,
    tenant TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'open'
        CHECK (state IN ('open','merged','distinct','closed')),
    reviewer TEXT, rationale TEXT, resolved_at TIMESTAMPTZ, expires_at TIMESTAMPTZ,
    CHECK (state = 'open' OR (reviewer IS NOT NULL AND resolved_at IS NOT NULL)),
    UNIQUE (tenant,id),
    FOREIGN KEY (tenant,candidate_id) REFERENCES candidate_pair(tenant,id)
);
CREATE TABLE merge_edge (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL,
    source_cluster_id BIGINT NOT NULL, destination_cluster_id BIGINT NOT NULL,
    inverse_of BIGINT, evidence_id BIGINT,
    actor TEXT NOT NULL, reason TEXT NOT NULL,
    assignment JSONB NOT NULL DEFAULT '[]'::JSONB,
    prior_source_version BIGINT NOT NULL, prior_destination_version BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (source_cluster_id <> destination_cluster_id),
    UNIQUE (tenant,id),
    FOREIGN KEY (tenant,source_cluster_id) REFERENCES identity_cluster(tenant,id),
    FOREIGN KEY (tenant,destination_cluster_id) REFERENCES identity_cluster(tenant,id),
    FOREIGN KEY (tenant,inverse_of) REFERENCES merge_edge(tenant,id),
    FOREIGN KEY (tenant,evidence_id) REFERENCES candidate_pair(tenant,id)
);
CREATE UNIQUE INDEX merge_edge_one_inverse ON merge_edge(inverse_of) WHERE inverse_of IS NOT NULL;
CREATE TABLE decision (
    id BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, review_id BIGINT,
    merge_edge_id BIGINT, type TEXT NOT NULL CHECK (type IN ('distinct','link','unlink')),
    actor TEXT NOT NULL, rationale TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (tenant,review_id) REFERENCES review_task(tenant,id),
    FOREIGN KEY (tenant,merge_edge_id) REFERENCES merge_edge(tenant,id)
);
CREATE OR REPLACE FUNCTION prevent_identity_history_change() RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'pairclerk history is append-only'; END; $$;
CREATE TRIGGER candidate_pair_immutable BEFORE UPDATE OR DELETE ON candidate_pair
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
CREATE TRIGGER person_version_immutable BEFORE UPDATE OR DELETE ON person_version
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
CREATE TRIGGER person_name_observation_immutable BEFORE UPDATE OR DELETE ON person_name_observation
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
CREATE TRIGGER match_run_immutable BEFORE UPDATE OR DELETE ON match_run
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
CREATE TRIGGER merge_edge_immutable BEFORE UPDATE OR DELETE ON merge_edge
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
CREATE TRIGGER decision_immutable BEFORE UPDATE OR DELETE ON decision
FOR EACH ROW EXECUTE FUNCTION prevent_identity_history_change();
