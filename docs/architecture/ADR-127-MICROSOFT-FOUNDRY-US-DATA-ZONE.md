# ADR-127: AI on Microsoft Foundry, US Data Zone only

Status: accepted (built and tested with recorded replies; not yet run against a live Foundry resource)

## Context

Bedrock access for the deployment account is still waiting on AWS support, so the workers cannot call a model. The
same models are offered on Microsoft Foundry, hosted on Azure: Claude Sonnet 5.5 and Claude Haiku 5.5 through the
Anthropic Messages API. Foundry has two deployment types for them: Global Standard (processed in any Azure region)
and Data Zone Standard (US) (processed only in the United States). There is no India data zone for Claude.

An earlier local attempt used an Azure OpenAI chat model with a regional deployment and a hashing "embedding" that
measured word overlap. Neither is kept: the product is built and evaluated on Claude, and hashing is not semantic
search.

## Decision

1. **One provider per deployment, no fallback.** A deployment's workers use Bedrock or Foundry, chosen in Terraform
   (`model_provider`) and matched by the lane's secret, which carries exactly one policy. A mismatch stops the worker.
   Bedrock stays in place for the return once access is granted; switching back is the same change in reverse.
2. **US Data Zone Standard only.** `FoundryPolicy` refuses Global Standard and regional Standard deployments, a
   resource outside a US region, and any model not offered on Data Zone Standard (US). The data plane cannot report a
   deployment's type, so `ops/azure/foundry_check.py` reads the resource and its deployments from Azure (Azure CLI,
   read-only) and `ops/aws/staging_secrets.py` writes no secret unless every approved deployment is
   `DataZoneStandard`, succeeded, and named after its model.
3. **Models.** Generate and extract: `claude-sonnet-5-5`. Rerank and verify: `claude-haiku-5-5` (the verifier must be
   a different model from the generator, as on Bedrock). Embeddings: `text-embedding-3-large` on the same resource,
   shortened to the index's 1024 dimensions. Claude has no embedding model; this is the one non-Claude model, and it
   only turns text into vectors.
4. **Same safeguards as Bedrock.** Redaction at egress, token ceilings checked before the call (a byte bound that
   never undercounts, so no counting call), priced routes with a review date, budget reservations, no retries in
   production, and errors that carry the HTTP status only (a response body can echo the prompt). Claude on Foundry
   does not accept `temperature`, so none is sent and outputs are not bit-for-bit repeatable; extended thinking is
   off so the output budget goes to the answer.
5. **Credentials.** The resource's API key is asked for without echoing it on the operator's machine and stored only
   in the two worker lanes' Secrets Manager secrets. It never appears in Terraform variables, files in the
   repository, environment variables or logs. The evaluation harness asks for it the same way.
6. **Network.** With Foundry, the two workers join a `model_egress` security group (HTTPS through the NAT gateway);
   they get no Bedrock IAM grants and the Bedrock endpoint is not created.
7. **Switching an existing deployment.** The migration task moves the extraction policy to the new extract model
   (owner, approval generation and on/off unchanged). Embeddings are stored per model, so the index job embeds every
   published rule again with the new model; the two sets are never compared.

## What customers are told

- Homepage, "Your data": AI runs in the United States, Claude and an OpenAI embedding model through Microsoft
  Foundry's US Data Zone, with Anthropic and Microsoft as processors.
- Data processing addendum 3.6 and Schedule C: storage stays in the deployment's AWS region; redacted text is
  processed in the United States; Microsoft and Anthropic are sub-processors. Anthropic is the independent data
  processor for Claude's prompts and outputs on Foundry, under Anthropic's Commercial Terms and Data Processing
  Addendum.
- Onboarding console: a step, "They accepted where AI runs", before the agreement is signed.

## Compliance notes (for counsel; not legal advice)

- India's DPDP Act (section 16) allows transfer abroad unless the government restricts the destination; DSCI's FAQ
  said no such list had been notified as of November 2025. Check again before each signature, and check sectoral
  rules that may be stricter for a given customer (RBI, SEBI, IRDAI).
- A customer that needs processing inside India cannot use this option today; it waits for Bedrock in Mumbai with
  `in.` profiles (ADR-116).
- Identifiers (PAN, Aadhaar, bank accounts, IFSC, cards, phone numbers, e-mail addresses) are masked before any text
  leaves, so what crosses the border is business text, not identity numbers. Names in documents are not masked.

## Consequences

- Live evaluation must be re-run on Foundry before any claim about answer quality (`--foundry-policy`).
- Foundry prices go in the policy file from the Foundry pricing page, with a review date; the example's rates are
  placeholders and its review date has passed on purpose.
- Model availability on Data Zone Standard (US) comes from Microsoft's documentation; `foundry_check.py` is the
  authority for a given resource.
