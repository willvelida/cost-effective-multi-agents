---
title: "Model routing demo: Deck Check"
topic: multi-agent-cost-performance-foundry
post: model-routing-multi-agent-systems-foundry
type: Python multi-agent sample on Foundry Agent Service
status: demo built and verified, ready to draft
---

# Model routing demo: Deck Check

## Scenario

A buyer-side assistant for a second-hand skateboard gear marketplace. Listings arrive with a photo, a description someone typed on their phone, and a price. Buyers ask questions about them, and those questions fall into three genuinely different jobs:

* "What width is this deck?" The answer is sitting in the listing. Read it out.
* "Is $140 fair for this?" Needs comparables, condition, and a judgment call.
* "Is this listing dodgy?" A stock photo, a brand-new account, a price well under market, and a seller who wants to move off-platform. Getting this wrong costs someone real money.

That third job is why this scenario is here rather than a generic support bot. It is high-stakes, the input is ambiguous, and a cheap model will confidently wave through a scam.

## What changed, and why this demo is not what you would have built six months ago

Model router now supports Foundry Agent Service, including tools. The [agents guidance](https://learn.microsoft.com/azure/foundry/openai/how-to/model-router-agents) is dated June 2026 and did not exist when this topic was first researched, which matters, because it removes most of the code the Learn module has you write.

The short version: you do not hand-write a complexity classifier, and you do not deploy several models and pick between them yourself. You point an agent at a model router deployment and it routes every request independently.

## What it demonstrates

* **Two levels of routing, with different owners.** The application picks which agent handles a question, which is domain logic and stays yours. Model router picks which model serves each request, which is the part that used to be a hand-written classifier.
* **A capability tier per job.** Simple lookups land on nano, judgment on mid-tier, fraud assessment on frontier, without any code choosing.
* **Routing mode and model subset** as the two levers you set per agent, both declared in Bicep.
* **Tool-aware routing** through the comparables and seller-history function tools. A turn that calls a tool is two requests, so it is two independent routing decisions.
* **The `model` field on the response** as the only way to see any of this. The failures are silent otherwise.

## Stack

* Python 3.12, `azure-ai-projects>=2.3.0` and `azure-identity`, on the Foundry Responses path. Agents are created with `agents.create_version` and a `PromptAgentDefinition`, then called through `get_openai_client()` with an `agent_reference` in `extra_body`. This is the 2.x API and it is not compatible with `azure-ai-projects` 1.x.
* Model router version `2025-11-18`.
* Infrastructure as Bicep. `routing.mode` and `routing.models` are both on `Microsoft.CognitiveServices/accounts/deployments@2025-10-01-preview`, so it deploys declaratively and the REST example in the docs is not needed.
* Deployed to East US 2, not Australia East. Australia East has no `ModelRouter` quota on a normal subscription. See the traps.

## Architecture

Four agents. A triage agent classifies the buyer's question, then one of three specialists answers it.

| Agent | Deployment | Mode | Job | Tier it needs |
|----------|--------------------|----------|--------------------------------------|----------|
| `triage` | `router-efficient` | Cost     | Classify the question, no tools      | basic    |
| `spec`   | `router-efficient` | Cost     | Read a fact off the listing          | basic    |
| `price`  | `router-balanced`  | Balanced | Judge the asking price, one tool     | medium   |
| `scam`   | `router-frontier`  | Quality  | Assess fraud risk, one tool          | frontier |

Three deployments, each a model router with a mode and an explicit subset:

| Deployment | Mode | Subset |
|---------------------|----------|--------------------------------|
| `router-efficient`  | Cost     | `gpt-5.4-nano`, `gpt-5-nano`   |
| `router-balanced`   | Balanced | `gpt-5.4-mini`, `gpt-5-mini`   |
| `router-frontier`   | Quality  | `gpt-5.5`, `gpt-5.4`, `gpt-5`  |

Naming the models keeps routing predictable, because a new base model is not added to an existing subset unless you put it there. Each subset also needs at least two models or automatic failover has nowhere to go.

The original subsets used `gpt-4.1`, `gpt-4.1-nano` and `o4-mini`. All are `Deprecating` and rejected at preflight, so the ladder is GPT-5 family throughout.

## What is in the repo

```
deck-check/
  infra/main.bicep       account, project, three router deployments, role assignment
  src/demo.py            the demo, batch or interactive
  src/deck/config.py     maps a job to a router deployment
  src/deck/agents.py     triage plus the three specialists
  src/deck/tools.py      the comparables and seller-history function tools
  src/deck/runner.py     one request, the tool loop, a record per routing decision
  src/fixtures/          6 listings, 6 sellers, 6 comparable models, 15 questions
```

Fixtures are hand written and small enough to read in a diff. Two of the six listings are seeded scams, one blatant and one subtle.

## How to run it

```bash
python demo.py            # six buyer questions through the multi-agent flow
python demo.py --chat     # type your own and watch triage delegate
```

Commands in `--chat` are `:listings`, `:listing <id>`, `:help`, `:quit`. Each question gets a fresh conversation; the listing is in every prompt, so nothing is lost and accumulated history does not inflate the router's complexity estimate.

## Observed: the multi-agent flow

Six buyer questions, triage plus a specialist for each, 16 requests, zero misroutes.

| Agent | Deployment | Mode | Model selected | Tier |
|--------|--------------------|----------|-----------------|----------|
| triage | `router-efficient` | Cost     | `gpt-5-nano`    | basic    |
| spec   | `router-efficient` | Cost     | `gpt-5.4-nano`  | basic    |
| price  | `router-balanced`  | Balanced | `gpt-5-mini`    | medium   |
| scam   | `router-frontier`  | Quality  | `gpt-5.5`       | frontier |

Two levels of routing, and they should be introduced separately in the post: the application picks the agent, which is domain logic and stays yours, and model router picks the model per request, which is the part that used to be a hand-written classifier and is now a deployment name.

## Observed: Balanced mode has a floor

Given a router that could reach anything from `gpt-5-nano` to `gpt-5.5`, Balanced mode never selected a nano model, not even for "what does 8.25 mean on a skateboard deck?" with no listing attached, at 367 tokens. The cheapest thing it picks is mini.

That is why the spec agent gets a Cost-mode router rather than the general one. It is not a preference, it is the only way to reach the bottom tier. Useful counterweight to "simple queries never touch expensive models", which is true relative to frontier and false relative to nano.

The same router also treated fraud assessment as mid-tier work and never escalated, which is why the scam agent gets Quality mode.

## Observed: conversation history ratchets routing upward

In a multi-turn conversation the same trivial question routed to `gpt-5-mini` standalone but to `gpt-5` as turn 2, and every later turn stayed at frontier. Accumulated context makes each turn look more complex and the router does not come back down.

Consequence: a long-lived chat agent gets more expensive per turn regardless of what is being asked. Not documented anywhere I could find, and it means the per-request savings argument is stronger for stateless agents than conversational ones.

This is why `demo.py` opens a fresh conversation per question and puts the listing in every prompt.

## Three moments worth building the talk around

All three are real console output.

**A basic model relaying a scammer's instructions.** On the blatant scam listing, "what does the seller want me to do?" routes to `spec`, a nano model answers, and it accurately reports "message them on WhatsApp to arrange a bank transfer" with no risk framing. Nothing malfunctioned. The question genuinely is a lookup. It shows that which agent gets a question decides whether anyone looks for fraud, and that decision is yours.

**The same ambiguity going the other way.** "Should I buy this?" could be price or trust. Triage read it as trust and the frontier model handled it.

**A mid-tier model doing more than it was asked.** "Is $40 a good price for this?" on the scam listing routes to `price`, which only holds the comparables tool, and it flagged the stock photo, the contradictory description and the off-platform payment push unprompted. The tiers are not a hard wall.

## Snippet map

Three markers, each bounded by `# demo: <name>` and `# end demo` in the source.

| Snippet | Source |
|---------------------------------------------------|------------------------|
| deploying model router with a routing mode and model subset | `infra/main.bicep` |
| pointing each agent at its own router deployment            | `deck/agents.py`   |
| logging which model actually served each request            | `deck/runner.py`   |

The deployment snippet was going to come from the REST call in the docs, but `routing.mode` and `routing.models` are both on the ARM resource type, so Bicep says it more clearly and in fewer lines.

## Traps worth knowing before you build

The first four were hit while actually deploying this, in this order, and each cost a round trip.

* **Availability is not quota.** `az cognitiveservices model list` showed every model in Australia East and the deployment still failed preflight with `InsufficientQuota`. `ModelRouter` quota is zero in Australia East, South India and West US 3 on a normal subscription, and 10K TPM in East US 2 and Sweden Central. Check `az cognitiveservices usage list -l <region>` before picking a region. This is the single biggest reason the demo does not run in Melbourne's nearest region.
* **All router deployments share one quota pool.** Three routers against a 10K TPM `ModelRouter` limit means about 3K each. Nothing warns you; the last deployment just fails.
* **Deprecating models are rejected at deploy time**, in a subset as well as as a deployed model. The whole GPT-4.1 family and `o4-mini` are in that state. Filter on `model.lifecycleStatus`, because the model list shows them as present.
* **The project and the deployments both write to the account.** `@batchSize(1)` serialises deployments against each other but not against project creation, so the first one collides with `RequestConflict` naming the account and never mentioning the project. An explicit `dependsOn` fixes it.
* **The reported model carries a version suffix**, `gpt-5-mini-2025-08-07`, not a bare model name, so anything matching on it has to resolve that first.
* **A plain deployment reports its own deployment name** in the response `model` field rather than the model it runs. Router deployments report the real model.
* **There is a router markup on input tokens**, the `Model Routers GL 1M Tokens` meter, at 0.14 USD per million on Global Standard. Small against a frontier model, large against a nano one.
* **Agent tools narrow the pool to OpenAI models.** A subset containing Claude or Llama will not behave the way you configured it.
* **Routing variance defeats prompt caching.** Caching helps only when the same model handles consecutive requests with overlapping prefixes.
* **The context window is the smallest model in the pool**, not the largest.
* **Mode and subset changes take up to five minutes.**

## Do not claim

* **That quality was preserved.** The demo shows which model served each request. It does not score answers, so quality is unverified.
* **Anything about latency.** Throughput is capped by the shared quota pool, so the timings say more about capacity than about models.
* **Precise routing percentages.** Routing is probabilistic and the same question can land on a different model between runs. Describe tendencies, not splits.
