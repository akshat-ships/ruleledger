-- Two more things a proposer hears about (M58): Ruleledger read what they sent and found no rule in it, and a rule
-- change from what they sent matched a rule already in force, so their material was added to it as evidence.
-- "Nothing found" is nobody's decision, so it has no actor.
ALTER TABLE proposal_updates DROP CONSTRAINT proposal_updates_event_check;
ALTER TABLE proposal_updates ADD CONSTRAINT proposal_updates_event_check
    CHECK (event IN ('taken_in','not_taken','nothing_found','published','not_approved','corroborated'));
ALTER TABLE proposal_updates DROP CONSTRAINT proposal_updates_check;
ALTER TABLE proposal_updates ADD CONSTRAINT proposal_updates_subject_check
    CHECK ((subject_type = 'submission') = (event IN ('taken_in','not_taken','nothing_found')));
ALTER TABLE proposal_updates ALTER COLUMN actor_id DROP NOT NULL;
ALTER TABLE proposal_updates ADD CONSTRAINT proposal_updates_actor_check CHECK ((actor_id IS NULL) = (event = 'nothing_found'));
