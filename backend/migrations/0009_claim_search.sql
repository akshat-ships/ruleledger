CREATE INDEX claim_versions_statement_fts ON claim_versions
    USING gin (to_tsvector('english',statement));
