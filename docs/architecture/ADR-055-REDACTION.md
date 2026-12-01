# ADR-055 — Identifier redaction before inference

Ports the legacy MVP's redaction (`app/core/redaction.py`) as `ai/redaction.py` and extends it for Indian finance operations: PAN, IFSC, bank account (with an account keyword, 9–18 digits), Aadhaar (Verhoeff checksum), payment card (Luhn checksum), phone and e-mail. GSTIN, amounts with currency symbols or Indian digit grouping, and invoice or PO numbers that fail the checksums are left intact so business meaning survives.

Redaction is enforced at provider egress (`BedrockModel.complete` for system and document, `BedrockEmbeddingModel` for embedding input), so no current or future caller can send identifiers by skipping a step. Extraction also redacts its input itself and maps each model quote back to the exact original text by position, so evidence is still verified against, and cited from, the stored source. The extraction prompt version moves to `proposal-v2`, which invalidates cached runs made with unredacted input.

Limits: pattern redaction is not a complete DLP control. Names, addresses and free-text bank details without a keyword are not detected; answer sentences written from redacted claims may show `[REDACTED_…]` while citations show the original statement to authorized users. Images sent to a future vision tier cannot be redacted this way and need a separate policy.
