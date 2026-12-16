-- Approval chains that follow the organisation (M38, ADR-114). A step may name its approvers from the structure
-- Microsoft Entra holds instead of fixed people: the submitter's manager, their manager's manager, or the reviewers
-- of this workspace in the submitter's department. The step's fixed people become its fallback, used when the
-- structure names nobody who can approve here (no manager on record, or the manager is not a reviewer).
--
-- Who a step resolves to is fixed when the change's chain starts and kept with the change, so a later directory
-- sync (someone changes manager or department) never moves an approval in progress. Rows are never edited.

ALTER TABLE approval_chain_steps
    ADD COLUMN members_from text NOT NULL DEFAULT 'fixed'
        CHECK (members_from IN ('fixed', 'manager', 'skip_manager', 'department')),
    ADD CHECK (members_from = 'fixed' OR NOT external);  -- client steps are always named people

CREATE TABLE candidate_step_members (
    organization_id text NOT NULL,
    workspace_id text NOT NULL,
    candidate_id text NOT NULL,
    step_name text NOT NULL,
    principal_id text NOT NULL,
    resolved_from text NOT NULL CHECK (resolved_from IN ('structure', 'fallback')),
    resolved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (organization_id, workspace_id, candidate_id, step_name, principal_id),
    FOREIGN KEY (organization_id, workspace_id, candidate_id) REFERENCES candidate_chains(organization_id, workspace_id, candidate_id),
    FOREIGN KEY (organization_id, principal_id) REFERENCES principals(organization_id, id)
);

ALTER TABLE candidate_step_members ENABLE ROW LEVEL SECURITY;
CREATE POLICY organization_scope ON candidate_step_members
    USING (organization_id = current_setting('ruleledger.organization_id', true))
    WITH CHECK (organization_id = current_setting('ruleledger.organization_id', true));
