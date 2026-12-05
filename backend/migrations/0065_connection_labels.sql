-- A name the owner gives a requested connection ("Northwind AP channel"), shown instead of provider identifiers (M14).
ALTER TABLE connector_onboarding_requests ADD COLUMN label text CHECK (label IS NULL OR length(btrim(label)) BETWEEN 1 AND 80);
