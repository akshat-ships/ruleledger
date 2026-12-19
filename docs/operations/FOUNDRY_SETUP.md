# Setting up Microsoft Foundry for the workers (ADR-127)

Everything here runs on your own machine with your own Azure and AWS sign-ins. Nothing is typed into chat, and no key
is written to a file.

## 1. Create the resource and three deployments (Azure portal)

1. In [ai.azure.com](https://ai.azure.com), create a Foundry resource in **East US 2** (any US region works; the
   policy names it). Note the resource name and its resource group.
2. Deploy each model below. For each one, choose the version hosted on Azure and set the deployment type to
   **Data Zone Standard** (US). Keep the deployment name equal to the model name.
   - `claude-sonnet-5-5`
   - `claude-haiku-5-5`
   - `text-embedding-3-large`
3. Claude models come through the Azure Marketplace: the subscription must be allowed to buy Marketplace offers, and
   the first deployment asks you to accept Anthropic's terms. That acceptance is a contract step: read it first.
4. Under the resource's Keys and Endpoint, keep the page open; you will paste a key into a hidden prompt later.

## 2. Write the policy file

Copy `infrastructure/azure/foundry-policy.example.json` to `~/private/foundry-policy.json` and fill in:

- `resource` and `location` (for example `eastus2`).
- Each route's `input_rate` and `output_rate` in nanodollars per token, from the Foundry pricing page
  ($2 per million tokens is 2000).
- `price_valid_until`: the date you will next check prices. Workers stop after it.

## 3. Check it against Azure

```
az login
PYTHONPATH=backend/src python ops/azure/foundry_check.py --policy ~/private/foundry-policy.json --resource-group <group>
```

It prints one line per deployment and `OK` only if every one is Data Zone Standard, ready, and named after its model.

## 4. Try it before deploying (optional, costs a few dollars)

```
PYTHONPATH=evaluation:backend/src python -m ruleledger_eval noise --foundry-policy ~/private/foundry-policy.json --max-usd 2
```

It asks for the key without showing it.

## 5. Staging secrets

In your staging config, replace `bedrock_policies` with:

```
"foundry": {"policy": "~/private/foundry-policy.json", "resource_group": "<group>"}
```

Run `ops/aws/staging_secrets.py` as before. It repeats the Azure check, then asks for the Foundry key (hidden), and
writes `model_provider: "foundry"` and empty `worker_model_ids` into the Terraform variables file.

## 6. Switching back to Bedrock later

Put `bedrock_policies` back in the config and re-run `staging_secrets.py`. The next window's migration moves the
extraction model back; embeddings for Titan V2 are rebuilt by the index job.
