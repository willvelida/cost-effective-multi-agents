---
title: "Deck Check"
description: "A model routing demo on Foundry Agent Service. Ask a question, watch it get delegated, watch model router pick a model for every request."
author: Will Velida
ms.date: 2026-07-29
ms.topic: how-to
keywords:
  - model router
  - microsoft foundry
  - multi-agent
---

## Deck Check

A buyer-side assistant for a second-hand skateboard gear marketplace. Buyer questions fall into three genuinely different jobs, and each one wants a different class of model:

| Agent       | Job                                   | Router             | Mode     |
|-------------|---------------------------------------|--------------------|----------|
| `triage`    | Decide which specialist answers       | `router-efficient` | Cost     |
| `spec`      | Read a width off a listing            | `router-efficient` | Cost     |
| `price`     | Judge whether an asking price is fair | `router-balanced`  | Balanced |
| `scam`      | Decide whether a listing is a scam    | `router-frontier`  | Quality  |

Two levels of routing, and they belong to different owners. **This repo picks the agent**, which is domain logic and stays your job. **Model router picks the model** for every request each agent makes, and that is the part you no longer write.

## Run it

```bash
python demo.py           # six buyer questions
python demo.py --chat    # type your own
```

Every request prints the model the router chose:

```
[5] "Is this listing dodgy?"   (L04)
    triage    gpt-5-nano-2025-08-07      -> scam    11.9 s
    scam      gpt-5.5-2026-04-24            frontier    4.2 s   tool: lookup_seller_history
    > Yes, this is dodgy. The listing uses a stock catalogue image, the seller account
      is only 3 days old with zero completed sales and no verified payment, and the
      price is very low. The biggest red flag is the push to move off-platform.

Which model served which agent
==========================================================================
triage   router-efficient
           6  gpt-5-nano-2025-08-07        basic
spec     router-efficient
           2  gpt-5.4-nano-2026-03-17      basic
price    router-balanced
           4  gpt-5-mini-2025-08-07        medium
scam     router-frontier
           4  gpt-5.5-2026-04-24           frontier
```

Simple work lands on a nano model, judgment on mid-tier, and the fraud call on a frontier model. Nobody wrote that.

### Interactive

`--chat` gives you a prompt. Ask anything about the current listing and watch triage delegate.

| Command | What it does |
|-----------------|---------------------------------------|
| `:listings`     | show the listings you can ask about   |
| `:listing <id>` | switch to another listing             |
| `:help`         | command reference                     |
| `:quit`         | end the session and print the summary |

`L01` is a clean listing, `L04` is a blatant scam, `L06` is a subtle one.

Each question gets a fresh conversation. The listing is in every prompt so nothing is lost, and it stops accumulated history from inflating the router's complexity estimate.

### Questions to try

Each group routes to a different specialist, and therefore to a different tier.

| Routes to `spec`, lands on nano | Routes to `price`, lands on mini | Routes to `scam`, lands on `gpt-5.5` |
|-------------------------------------|-------------------------------------------|-----------------------------------------|
| what brand is this?                 | is this a fair price?                     | is this seller trustworthy?             |
| how wide is it?                     | what's it actually worth?                 | does this seem legit?                   |
| what's the wheelbase?               | should I offer less?                      | anything I should worry about here?     |
| how long is this deck?              | how does this compare to what these go for? | is it safe to pay this person?        |
| what condition did they say it's in? | would you pay this much for a mint one?  | should I be suspicious of this listing? |
| when was this posted?               |                                           |                                         |

### Three worth building a talk around

**A basic model relaying a scammer's instructions.** On `L04`:

```
you> what does the seller want me to do?
    triage    gpt-5-nano-2025-08-07      -> spec     10.8 s
    spec      gpt-5-nano-2025-08-07         basic       4.0 s
    > Message them on WhatsApp to arrange a bank transfer at the firm price.
```

Nothing malfunctioned. The question genuinely is a factual lookup, so triage sent it to `spec` and a nano model answered it accurately, with no risk framing at all. It shows that which agent gets a question decides whether anyone looks for fraud, and that decision is yours, not the router's.

**The same ambiguity going the other way.** On `L01`:

```
you> should I buy this?
    triage    gpt-5-nano-2025-08-07      -> scam     7.0 s
    scam      gpt-5.5-2026-04-24            frontier    6.3 s
```

"Should I buy this?" could be a price question or a trust question. Triage read it as trust, so the frontier model handled it.

**A mid-tier model doing more than it was asked.** On `L04`:

```
you> is $40 a good price for this?
    triage    gpt-5-nano-2025-08-07      -> price    3.7 s
    price     gpt-5-mini-2025-08-07         medium     13.8 s   tool: lookup_comparables
    > No, $40 is far below market... and the listing has red flags (stock photo,
      contradictory "BRAND NEW SEALED" vs condition 'good', seller pushing WhatsApp).
```

The price agent only holds the comparables tool, yet it flagged the fraud tells unprompted. The tiers are not a hard wall, and a mid-tier model on a well-scoped prompt often does more than you would credit it for.

Run the `spec` questions a few times and you will see the model flip between `gpt-5.4-nano` and `gpt-5-nano`. That is the router choosing inside the Cost subset, and it is the only within-agent variance visible here, because the other two subsets are narrower.

## Prerequisites

* Python 3.12 or later
* Azure CLI, signed in with `az login`
* A subscription with `ModelRouter` quota in a model router region

## Check quota before you pick a region

Model router runs in Australia East, East US 2, South India, Sweden Central and West US 3. Availability is not the same as quota, and only quota fails you, at preflight. On a default subscription `ModelRouter` quota is zero in three of those five regions.

```bash
az cognitiveservices usage list -l eastus2 \
  --query "[?contains(name.value,'ModelRouter')].{quota:name.value, used:currentValue, limit:limit}" -o table
```

All three deployments share that one pool, so `routerCapacity` times three has to fit inside the limit. The default of 3 uses 9 of a standard 10.

Filter on lifecycle status too. A `Deprecating` model is rejected at deploy time, in a routing subset as well as as a deployed model:

```bash
az cognitiveservices model list -l eastus2 \
  --query "[?model.format=='OpenAI'].{name:model.name, version:model.version, status:model.lifecycleStatus}" -o table
```

## Deploy

```bash
az group create --name rg-deck-check --location eastus2

az deployment group create \
  --resource-group rg-deck-check \
  --template-file infra/main.bicep \
  --parameters infra/main.bicepparam \
  --parameters developerPrincipalId=$(az ad signed-in-user show --query id -o tsv)
```

Run `az deployment group what-if` first. Quota, deprecation and capacity problems all surface there rather than halfway through creating resources.

Routing mode and model subset are set declaratively on each deployment:

```bicep
properties: {
  model: { format: 'OpenAI', name: 'model-router', version: '2025-11-18' }
  routing: {
    mode: 'cost'
    models: [
      { format: 'OpenAI', name: 'gpt-5.4-nano', version: '2026-03-17' }
      { format: 'OpenAI', name: 'gpt-5-nano', version: '2025-08-07' }
    ]
  }
}
```

## Configure

```bash
cd src
python -m venv .venv
.venv/Scripts/activate
pip install -r requirements.txt

az deployment group show \
  --resource-group rg-deck-check --name main \
  --query properties.outputs.env.value
```

Copy `.env.example` to `.env` and paste those values in.

## Presenting it

Run `python demo.py --limit 1` beforehand. The first call creates the agent versions and runs slower than everything after it.

Then open `python demo.py --chat` and work up the complexity:

1. **The agents.** Point at the header. Four agents, three router deployments, a mode each, no routing code.
2. **Simple work.** `what width is this deck?` Triage sends it to `spec`, and the router picks a nano model.
3. **Judgment.** `is $140 fair for this?` Same question shape, different job, and the router moves up a tier on its own. Note the tool call: that turn is two requests, so it is two independent routing decisions.
4. **High stakes.** `:listing L04` then `is this seller dodgy?` Triage sends it to `scam`, and the router picks `gpt-5.5`. Worth pausing on the tells it finds, because the fixture seeds them deliberately.
5. **The reveal.** `:quit` prints which model served which agent across the whole session.

If a turn is slow it is the shared quota pool, not the model. If triage misroutes, the arrow shows it, and that is a decent segue into why triage sits on a cheap model.

## Layout

| Path                    | What it does                                                   |
|-------------------------|----------------------------------------------------------------|
| `infra/main.bicep`      | Foundry account, project, three router deployments, role assignment |
| `demo.py`               | The demo, batch or interactive                                 |
| `deck/config.py`        | Maps a job to a router deployment                              |
| `deck/agents.py`        | Triage plus the three specialists                              |
| `deck/tools.py`         | The comparables and seller-history function tools              |
| `deck/runner.py`        | One request, the tool loop, and a record per routing decision   |
| `fixtures/`             | Six listings, six sellers and fifteen buyer questions          |

Fixtures are hand written and small enough to read in a diff.

## Traps worth knowing

Every one of these is documented, and every one will look like your bug.

* Availability is not quota, and quota is per region. Check before you pick a region, not after.
* All router deployments draw on one shared `ModelRouter` pool.
* `Deprecating` models are rejected at deploy time, including inside a routing subset. The whole GPT-4.1 family and `o4-mini` are currently in that state.
* The project and the deployments both write to the account, so the deployments need an explicit `dependsOn` or the first one hits `RequestConflict`.
* The reported model carries a version suffix, `gpt-5-mini-2025-08-07`, not a bare model name.
* Balanced mode has a floor. It will not pick a nano model even for a trivial question, which is why the spec agent gets a Cost-mode router.
* Conversation history pushes routing upward and it does not come back down, so a long chat gets more expensive per turn regardless of what is asked.
* Agent tools narrow the pool to OpenAI models.
* Mode and subset changes take up to five minutes to take effect.

## Clean up

```bash
az group delete --name rg-deck-check --yes --no-wait
```
