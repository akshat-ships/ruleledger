ALTER TABLE microsoft_employee_consents ADD COLUMN renewal_token uuid;
ALTER TABLE microsoft_employee_consents ADD COLUMN renewal_until timestamptz;
ALTER TABLE microsoft_employee_consents ADD CHECK ((renewal_token IS NULL)=(renewal_until IS NULL));
