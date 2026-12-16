# ADR-116: Everything in Mumbai, and AI processing kept in India

Status: accepted (M43, 2026-12-16)

## Context

The first customers are Indian shared-services and AP teams. Their data (vendors, bank details, PAN, client mail) is
personal and commercial data under India's DPDP Act, whose security, breach and retention duties apply from May 2027,
and their IT teams ask where data and AI processing happen. Staging ran in us-east-1. The founder decided on
16 Dec 2026 to move the whole AWS deployment to Asia Pacific (Mumbai), `ap-south-1`. No second AI provider.

Amazon Bedrock offers an India geographic inference profile (`in.` prefix) for Claude that routes only between Mumbai
and Hyderabad (`ap-south-2`). The code knew the `us`, `eu`, `apac` and `jp` profiles only, in three places: the
worker's policy check, the gateway's "profile models cannot count tokens" rule, and Terraform's IAM statements. An
`in.` model would have been refused by the first, called the unsupported CountTokens in the second, and been granted
the wrong resource in the third. The broader `apac.` profile was accepted in Mumbai although it may process prompts in
other Asia Pacific countries.

## Decision

- `in.` profiles are recognised everywhere a profile is: geography Mumbai and Hyderabad.
- **A deployment in Mumbai or Hyderabad accepts only `in.` profiles** (and direct in-region model IDs such as Titan
  Embeddings V2). `apac.` and `global.` profiles are refused there, so no prompt leaves India. Outside India nothing
  changes.
- The example worker policy moves to `bedrock-policy.ap-south-1.example.json`: Titan Text Embeddings V2 in-region,
  Claude Sonnet 5 for generation and extraction, Claude Haiku 4.5 for reranking and verification, all through `in.`
  profiles. These are the Claude models AWS listed for the India profile when it launched (29 Sep 2026); Sonnet 5.5
  and Haiku 5.5 were not listed. Check the console before copying IDs.
- Staging examples, the bootstrap hint and the setup guide use `ap-south-1`. The infrastructure was already
  region-parameterised; nothing else in Terraform or the workflows names a region.
- The move itself is an operation the founder runs (`docs/operations/MOVE_TO_MUMBAI.md`): the bootstrap creates
  account-wide resources with fixed names (the GitHub sign-in provider, two roles, the DNS zone), so Mumbai cannot be
  built beside us-east-1; us-east-1 staging is removed first, and its data is synthetic.

## Consequences

- Data at rest, compute and AI processing stay in India; the security pack can say so.
- Model choice in India follows what the India profile offers, which may lag the newest Claude models.
- The Bedrock access block on the account is not solved by moving; it is per account.
- Prices in Mumbai differ from us-east-1; the worker policies need Mumbai prices and a fresh review date.
