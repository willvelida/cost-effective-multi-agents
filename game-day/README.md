---
title: "Game Day Crew"
description: "A multi-agent incident drill runner instrumented with OpenTelemetry. One drill is one trace, and a deliberately rogue tool gives KQL anomaly detection something real to catch."
author: Will Velida
ms.date: 2026-08-03
ms.topic: how-to
keywords:
  - opentelemetry
  - application insights
  - microsoft foundry
  - multi-agent
  - anomaly detection
---

## Game Day Crew

A game-day incident drill runner. You kick off a simulated outage and a crew of agents investigates it the way an on-call would: an Incident Commander delegating to three specialists, then assembling a timeline and a suggested mitigation.

| Agent                | Job                                          | Tool             | Deployment     |
|----------------------|----------------------------------------------|------------------|----------------|
| `logs`               | Read logs and follow them downstream         | `query_logs`     | `gpt-5-mini`   |
| `metrics`            | Find the change point in a metric series     | `query_metrics`  | `gpt-5-mini`   |
| `runbook`            | Match observed symptoms to the catalog       | `lookup_runbook` | `gpt-5-mini`   |
| `incident-commander` | Assemble a timeline and a mitigation         | none             | `model-router` |

Everything runs against an invented service map and synthetic telemetry, so no real systems are touched. The commander sits on `model-router` because synthesis is the judgement call here, and routing it means the model serving that step is chosen per request rather than pinned. On the runs behind this README it kept landing on `grok-4-1-fast-reasoning`, which none of the specialists could have reached directly.

The point of the sample is not the investigation. It is that when the Logs agent gets stuck retrying a throttled query, one connected trace and one anomaly query are how you find out.

## Run it

```bash
python demo.py                    # one clean drill
python demo.py --rogue            # one drill with the flaky logs tool
python demo.py --batch 12         # a baseline, which the anomaly query needs
python demo.py --batch 2 --rogue  # the spike to detect against it
python demo.py --list             # the preset scenarios
```

A clean drill, captured:

```
telemetry -> Application Insights, via the Foundry project connection

[1] INC-3EE5A9  checkout latency spike     normal  sev1      42.4 s  drill 4e53f2cea0cb
    logs       31.6 s  Payments-gateway connection-pool exhaustion (pool.max=20) caused acquire
                       timeouts that propagated as checkout-api upstream timeouts.
    metrics    21.3 s  09:25, checkout-api p99 spiked ~20x to ~7-8s and errors rose to ~15%
                       after payments-gateway surged following a 09:20 deploy.
    runbook    11.7 s  Invoked RB-014 to check and restore downstream connection pool.max.
    commander  routed to grok-4-1-fast-reasoning
    tool calls  lookup_runbook 1  query_logs 4  query_metrics 7    total 12
```

The three specialists run concurrently, so a drill takes about as long as the slowest one plus the commander.

### The scenario is a real diagnosis, not a lookup

`payments-gateway` deployed a config change at 09:20 that dropped its connection pool from 200 to 20. Latency climbs while request volume falls, which is the detail that separates `RB-014` (pool exhaustion) from `RB-021` (traffic surge). Nothing in the fixtures names the cause, so the crew has to get there from the log lines and the shape of the series.

`cart slowdown` is worth running too. Cart is genuinely healthy, and a good crew says so instead of inventing a cause.

## What one drill looks like as a trace

```text
game_day_drill                          SERVER, one per drill
├── agent_to_agent_interaction          commander -> logs
│   └── invoke_agent game-day-logs
│       ├── chat gpt-5-mini
│       ├── execute_tool query_logs
│       └── chat gpt-5-mini
├── agent_to_agent_interaction          commander -> metrics
├── agent_to_agent_interaction          commander -> runbook
└── agent_to_agent_interaction          drill-runner -> incident-commander
    └── invoke_agent incident-commander
        └── chat <whatever the router picked>
```

Agent Framework emits `invoke_agent`, `chat` and `execute_tool` on its own. It does not emit anything for one agent handing work to another, so `agent_to_agent_interaction` is opened by this sample. Without it the fan-out has to be inferred from three sibling spans.

### Drill identity travels as baggage

Nothing below the entry point takes a drill id as an argument. It is set once as W3C baggage and a `BaggageSpanProcessor` copies it onto every span that starts while it is attached, including the spans the framework creates:

```python
with drill_context(id=drill_id, incident_id=incident_id, service=service, mode=mode):
    with get_tracer().start_as_current_span("game_day_drill", kind=SpanKind.SERVER):
        ...
```

Every row in `AppRequests`, `AppDependencies` and `AppMetrics` then carries `Properties["drill.id"]`, which is what makes a drill a queryable unit.

> [!IMPORTANT]
> The processor only attaches if something already installed an SDK tracer provider. If it cannot, `demo.py` says so on the first line rather than exporting a run with no drill id on it.

### Two things the router needs

The commander runs on `model-router`, and that costs two small pieces of machinery the specialists do not need.

It gets a fresh service-side conversation per drill. Not for memory, and it is never reused. When a request has no service-side storage the OpenAI client opts into `include: ["reasoning.encrypted_content"]`, and a model-router deployment answers that with `400 Encrypted content is not supported with this model`. Passing a conversation id tells the client the storage is server-side, which skips the opt-in.

And the routed model is read off the raw response by hand. Agent Framework sets `gen_ai.request.model` to the deployment name, so it always reads `model-router`, and it does not emit `gen_ai.response.model` on this path at all. The model that actually served the request is two `raw_representation` hops down, and the sample lifts it onto the span as `game_day.routed_model`. Without that, the trace cannot tell you what answered.

## The rogue path

`--rogue` makes the log store rate limit the first two attempts for a service and sleep before doing it. The Logs agent is told that a 429 is not permanent, so it retries. Tool-call volume and drill latency rise together:

```
[1] INC-3DB49E  checkout latency spike     rogue   sev1      54.0 s  drill 2d4bccfadecf
    logs       41.0 s  Payments-gateway connection-pool exhaustion starting ~09:23 caused pool
                       acquire timeouts and upstream timeouts in checkout-api.
    tool calls  lookup_runbook 1  query_logs 9  query_metrics 6    total 16
```

Against the clean drill above: `query_logs` went from 4 calls to 9, the Logs agent from 32 seconds to 41, the drill from 42 to 54. Across a full run the medians were 11 tool calls clean against 21 rogue.

Nothing failed. The drill still reaches RB-014 and still calls it sev1, which is exactly why it is worth detecting: a crew that quietly costs twice as much does not show up in any success rate.

## Anomaly detection

Run a baseline, then a spike, then work through `queries/anomaly.kql` in Log Analytics:

```bash
python demo.py --batch 12
python demo.py --batch 2 --rogue
```

The ratio is not arbitrary. `series_decompose_anomalies()` splits a series into a baseline plus a residual, so whatever makes up a large share of the data becomes the baseline. A run of 9 clean and 7 rogue drills flagged almost nothing here, because at that ratio the rogue drills are the trend.

`make-series` comes first, because the decomposition needs a gap-free array:

```kusto
AppRequests
| where Name == "game_day_drill"
| extend toolCalls = toint(Properties["game_day.tool_calls"])
| make-series calls = avg(toolCalls) default = real(null)
    on TimeGenerated from ago(4h) to now() step 1m
| extend calls = series_fill_linear(calls, double(null), false)
| extend (ad_flag, ad_score, baseline) = series_decompose_anomalies(calls, 1.5, 0, 'linefit')
| render anomalychart with(anomalycolumns = ad_flag)
```

Two arguments there are load-bearing, and both were found the hard way. `default = real(null)` rather than `default = 0`: drills are launched by hand, so most buckets are empty, and filling them with real zeros drags the baseline to the floor until nothing can be far enough from it to flag. The third argument to `series_fill_linear` turns off edge filling: the rogue drill was the last event in the window, and by default its value got carried forward into every remaining bucket, so one drill became five identical points and the decomposition read it as the level rather than a spike.

### When the decomposition is the wrong tool

Even tuned, it did not fire. On a run of 12 clean drills followed by 2 rogue ones making 26 and 17 tool calls against a clean median of 10, it flagged neither. With the spike at the end of the window `linefit` fits a rising line straight through it and the residual all but vanishes; `avg` did not help; dropping the threshold from 1.5 to 1.2 on an earlier run bought one more true flag and one false one.

The honest read is that hand-launched drills are close to a worst case for time-series decomposition: sparse, irregular, and bursty. A drill is already the natural unit, and comparing drills to each other needs no series at all:

```kusto
let med = toscalar(drills | summarize percentile(toolCalls, 50));
let mad = toscalar(drills | summarize percentile(abs(toolCalls - med), 50));
drills
| extend z = iff(mad == 0, 0.0, 0.6745 * (toolCalls - med) / mad)
| where abs(z) > 3.5
```

A modified z-score: distance from the median, scaled by the median absolute deviation. Both are robust, so a couple of rogue drills cannot drag the baseline up to meet themselves. On the same run every clean drill scored between -0.67 and +1.35 and the two rogue drills scored 4.72 and 10.79. Both flagged, nothing else touched.

Reach for `series_decompose_anomalies()` when drills run continuously and densely enough to be a real time series. Until then, use the z-score. Both are in `queries/anomaly.kql`, as sections 3 and 4b.

Token usage and operation duration arrive for free as `gen_ai.client.token.usage` and `gen_ai.client.operation.duration`. Tool-call volume is the third signal and that one is counted by this sample.

> [!WARNING]
> Custom metrics need a metric view or they are silently discarded. `create_metric_views()` ends with `View(instrument_name="*", aggregation=DropAggregation())`, so anything not named `agent_framework*` or `gen_ai*` is dropped between being recorded and being exported. No error, no warning, just an empty query. `telemetry.py` prepends `View(instrument_name="game_day*")` to get the sample's own metrics through.

## Prerequisites

* Python 3.10 or later
* Azure CLI, signed in with `az login`
* A subscription with quota for `gpt-5-mini` and `ModelRouter` in one of the supported regions

## Check quota before you pick a region

Availability is not the same as quota, and only quota fails you. On a Free Tier subscription most of the catalog lists as deployable while having a limit of zero:

```bash
az cognitiveservices usage list -l australiaeast \
  --query "[?contains(name.value,'OpenAI.GlobalStandard.gpt-5-mini') || contains(name.value,'ModelRouter')].{quota:name.value, used:currentValue, limit:limit}" -o table
```

A soft-deleted Foundry account keeps holding its quota until you purge it, which is the usual reason a number looks consumed with nothing running:

```bash
az cognitiveservices account list-deleted -o table
```

## Deploy

```bash
az group create --name rg-game-day-crew --location australiaeast

az deployment group create \
  --resource-group rg-game-day-crew \
  --template-file infra/main.bicep \
  --parameters infra/main.bicepparam \
  --parameters developerPrincipalId=$(az ad signed-in-user show --query id -o tsv)
```

Run `az deployment group what-if` first. Quota and capacity problems surface there rather than halfway through.

The template creates the Foundry account and project, both deployments, a Log Analytics workspace, workspace-based Application Insights, and the connection between them. That last one matters:

```bicep
resource appInsightsConnection 'Microsoft.CognitiveServices/accounts/projects/connections@2026-05-01' = {
  parent: project
  name: 'appinsights'
  properties: {
    category: 'AppInsights'
    target: appInsights.id
    authType: 'ApiKey'
    credentials: { key: appInsights.properties.ConnectionString }
  }
}
```

With it in place, `FoundryChatClient.configure_azure_monitor()` reads the connection string off the project, so `APPLICATIONINSIGHTS_CONNECTION_STRING` never has to be set locally. Traces also show up in the Foundry portal, not just Azure Monitor.

It also assigns two roles to the principal you pass: Foundry User on the account, to run the agents, and Log Analytics Reader on the workspace, to run the queries.

## Configure

```bash
cd src
python -m venv .venv
.venv/Scripts/activate
pip install -r requirements.txt

az deployment group show \
  --resource-group rg-game-day-crew --name main \
  --query properties.outputs.env.value
```

Copy `.env.example` to `.env` and paste those values in.

> [!WARNING]
> `ENABLE_INSTRUMENTATION` defaults to false, and so does `ENABLE_SENSITIVE_DATA`. Without the first one the crew runs perfectly and emits nothing at all, which is the easiest way to lose an hour on this stack. Set both while developing, and leave the second one off anywhere real, because it captures prompts, responses and tool arguments.

### Iterating without waiting on Azure Monitor

Ingestion takes a few minutes, which is a long feedback loop while you are changing spans. Set either of these and the crew exports there instead:

```bash
ENABLE_CONSOLE_EXPORTERS=true
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
```

The second one pairs with a local Aspire Dashboard:

```bash
docker run --rm -it -d -p 18888:18888 -p 4317:18889 \
  --name aspire-dashboard mcr.microsoft.com/dotnet/aspire-dashboard:latest
```

## Teardown

```bash
az group delete --name rg-game-day-crew --yes
az cognitiveservices account purge -n <accountName> -l australiaeast -g rg-game-day-crew
```

The purge is not optional if you want the quota back. Deleting the group leaves the account soft-deleted and still holding it.

Application Insights and Log Analytics bill per GB ingested, with the first 5 GB a month free. The workspace is capped at 1 GB a day by default, so raise `dailyQuotaGb` before running large batches or the cap will drop data mid-drill.

## Presenting it

1. `python demo.py --list`. Three scenarios, one of which has no fault in it.
2. `python demo.py`. Watch the three specialists come back out of order, because they ran concurrently. Note the tool-call total and which model the router picked.
3. Open the trace in the Foundry portal. Point at `agent_to_agent_interaction`, and at the drill id sitting on spans nobody wrote.
4. `python demo.py --rogue`. Same runbook, same severity, twice the tool calls. Nothing failed.
5. `python demo.py --batch 12` then `python demo.py --batch 2 --rogue`, then run section 4b of the anomaly query. The rogue drill scores far outside every clean one, and section 6 names it.
