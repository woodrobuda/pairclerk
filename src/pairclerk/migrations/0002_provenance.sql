CREATE INDEX review_task_open ON review_task(tenant,state,expires_at);
CREATE INDEX membership_cluster ON cluster_membership(tenant,cluster_id,effective);
