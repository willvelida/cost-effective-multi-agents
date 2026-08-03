---
title: "Multi-Agent Observability demo: the game-day crew"
topic: multi-agent-observability-opentelemetry
type: python-cli-app
status: draft
---

# Multi-Agent Observability demo: the game-day crew

## Scenario

A game-day incident drill runner. You kick off a simulated outage (say, "checkout latency spike"), and a crew of agents runs the investigation the way an on-call would: an Incident Commander delegating to a Logs agent, a Metrics agent, and a Runbook agent, then assembling a short incident timeline and a suggested mitigation. It's a training tool, not a real responder. The whole thing runs against an invented service map and synthetic telemetry, so nobody's real systems are touched. It needs multiple agents (three specialists plus a commander) and it needs observability, because when the Logs agent gets stuck retrying a slow query, one connected trace and an anomaly query are how you spot it. The scenario is original: the topic's docs use a weather agent and the KQL tutorial uses the Usage table, and this repo's only other demo is a football transfer-window one. Swap the incident domain for any "coordinator plus specialists investigate a problem" setup without changing the patterns.

## What it demonstrates

* **Fan-out and agent-to-agent interaction** maps to the Incident Commander delegating to the three specialist agents (`invoke_agent`, `agent_to_agent_interaction` spans).
* **Context propagation (W3C Trace Context + baggage)** maps to an `incident_id` / `drill_id` / `service` baggage set once and carried across every agent, so one drill is one connected trace.
* **GenAI semantic conventions** maps to the `gen_ai.*` spans the agents emit, and `execute_tool` spans on the tools.
* **Azure Monitor OpenTelemetry Distro to Application Insights** maps to the telemetry setup that exports the trace.
* **Custom span attributes for agent decisions and tool calls** maps to the spans tagged with each agent's finding (suspected cause, matched runbook id, severity).
* **Telemetry signals for anomaly detection** maps to per-drill token usage, latency, and tool-call volume landing in Application Insights / Log Analytics.
* **The rogue path** maps to a flaky, rate-limited logs tool that makes the Logs agent retry, spiking tool-call volume and latency, the anomaly the KQL demo catches.
* **KQL anomaly detection** maps to `make-series` plus `series_decompose_anomalies()` over the drill metrics, with a log alert.

## Stack and prerequisites

* Python 3.10 or later, which is the floor for the Agent Framework samples and every code sample in the Foundry tracing docs.
* `agent-framework-foundry`, for the `FoundryChatClient` and the `agent_framework.observability` helpers.
* `azure-monitor-opentelemetry`, for `configure_azure_monitor()`, plus `microsoft-opentelemetry` for the Microsoft distro's baggage attributes.
* `azure-identity`, for the credential.
* An Azure AI Foundry project with a chat model deployment.
* An Application Insights resource connected to the project, backed by a Log Analytics workspace.
* Auth: `AzureCliCredential` or `DefaultAzureCredential` (`az login`) with the appropriate Azure AI role.
* Env vars: `PROJECT_ENDPOINT`, `APPLICATIONINSIGHTS_CONNECTION_STRING`, `MODEL_DEPLOYMENT_NAME`, `ROUTER_DEPLOYMENT_NAME`.
* Also `ENABLE_INSTRUMENTATION=true`, and `ENABLE_SENSITIVE_DATA=true` while developing. Both default to false, so without them the crew runs and emits nothing, which is the easiest way to lose an hour on this stack.

## Set up Azure

Everything the demo needs is created fresh in its own resource group. Nothing from another topic is reused, so the drill telemetry stays isolated and the whole demo tears down with a single `az group delete`.

Checked against Will's subscription on 2026-08-03 (Azure Benefit Subscription, `96539a54-3b23-4128-afed-a22d88a8a523`): `Microsoft.CognitiveServices`, `Microsoft.OperationalInsights`, and `Microsoft.Insights` are all `Registered`. The subscription sits on the **Free Tier** (Tier 0) of Foundry's quota tiers, which is what decides the model choice below. There are no live Foundry accounts left, so the demo starts from nothing. One account, `deckcheckybpflqmm7qg62` in eastus2, is soft-deleted and still holds 9 units of `model-router` quota; a soft-deleted Cognitive Services account keeps its quota until it is purged.

Region: australiaeast. It carries every model the crew needs, and it is the closest region to Will.

What gets created:

| Resource                     | Suggested name          | Detail                              |
|------------------------------|-------------------------|-------------------------------------|
| Resource group               | `rg-game-day-crew`      | australiaeast                       |
| Foundry account (AIServices) | `foundry-game-day-crew` | S0, custom subdomain, australiaeast |
| Foundry project              | `game-day-crew`         | on that account                     |
| Chat model deployment        | `gpt-5-mini`            | GlobalStandard, capacity 100        |
| Chat model deployment        | `model-router`          | GlobalStandard, capacity 10         |
| Log Analytics workspace      | `log-game-day-crew`     | australiaeast                       |
| Application Insights         | `appi-game-day-crew`    | workspace-based, on that workspace  |

### Model choice, tested rather than assumed

On the Free Tier only a handful of models carry quota, so most of the catalog lists as deployable while actually deploying to nothing. That gap is why the build has a step that tests the deployments against the real environment before the crew is written. Verified in australiaeast on 2026-08-03:

| Model                                                               | Quota                         | Verdict                             |
|---------------------------------------------------------------------|-------------------------------|-------------------------------------|
| `gpt-5-mini`                                                        | 500, none used                | deploys                             |
| `gpt-4.1-mini`                                                      | 200, none used                | deploys                             |
| `o4-mini`                                                           | 100, none used                | deploys, a reasoning model          |
| `model-router`                                                      | 30, 9 held by a soft-delete   | deploys, 21 units free today        |
| `Phi-4`, `Llama-3.3-70B-Instruct`, and the rest of the MaaS catalog | 20 each                       | deploys, no quota increases allowed |
| `gpt-5`, `gpt-5.4`, and the rest of the gpt-5 family                | 0 limit, 0 available capacity | does not deploy                     |

`gpt-5.4` is the case that proves the point. australiaeast lists it as deployable at `2026-03-05`, but the Model Capacities API reports 0 available capacity for this subscription, so a direct deployment fails. Will has still used `gpt-5.4` here, through `model-router`: version `2025-11-18` routes across 28 models including `gpt-5.4`, `gpt-5.4-mini`, and `gpt-5.5`, and none of them need a deployment of their own. So the crew runs `gpt-5-mini` as the workhorse with a `model-router` deployment beside it, which reaches the frontier models Free Tier will not hand over directly and makes `gen_ai.response.model` vary call to call, giving the KQL a real dimension to group token usage and latency by.

Quota is not self-service. There is no API to request more: increases go through the [quota request form](https://aka.ms/oai/stuquotarequest), and tier upgrades happen on their own based on consumption. The demo is built to fit inside Free Tier rather than to wait on an approval.

Steps:

1. Confirm the three providers are still registered, and register any that are not. Code goes here (`az provider show` / `az provider register`).
2. Purge the soft-deleted `deckcheckybpflqmm7qg62` account to reclaim its 9 units of `model-router` quota, or skip this and work inside the 21 units still free. Code goes here (`az cognitiveservices account list-deleted` / `az cognitiveservices account purge`).
3. Create the resource group in australiaeast. Code goes here (`az group create`).
4. Create the Foundry account in the new group, an `AIServices` Cognitive Services account with a custom subdomain. Code goes here (`az cognitiveservices account create --kind AIServices`).
5. Create the Foundry project on that account. Code goes here.
6. Test the candidate models against the real environment before committing to any of them, because the quota table and the catalog disagree. For each candidate, three checks: the region offers it (`az cognitiveservices model list`), the subscription has a non-zero limit (`az cognitiveservices usage list`), and there is capacity left to take (the Model Capacities API). Then attempt the deployment, and delete it again if it is not one the crew keeps. Record what passed, so the model table above stays honest. Code goes here.
7. Deploy `gpt-5-mini` at GlobalStandard with capacity 100, enough headroom that four agents running batches of drills do not hit real 429s that muddy the deliberate rogue path. Code goes here (`az cognitiveservices account deployment create`).
8. Deploy `model-router` at version `2025-11-18` and GlobalStandard, capacity 10, which fits whether or not the soft-deleted account gets purged. Code goes here.
9. Grab the project endpoint for `PROJECT_ENDPOINT`, and the two deployment names for `MODEL_DEPLOYMENT_NAME` and `ROUTER_DEPLOYMENT_NAME`. Code goes here.
10. Create the Log Analytics workspace in the new group. Code goes here (`az monitor log-analytics workspace create`).
11. Create the workspace-based Application Insights against it. Code goes here (`az monitor app-insights component create --workspace ...`).
12. Grab the connection string for `APPLICATIONINSIGHTS_CONNECTION_STRING`. Code goes here (`az monitor app-insights component show --query connectionString`).
13. Connect Application Insights to the Foundry project, so traces show in the Foundry portal as well as Azure Monitor. Code goes here.
14. Assign the `Azure AI User` role on the new Foundry account to the signed-in user. Code goes here (`az role assignment create`).

Teardown: delete the resource group when the drills are done, which removes the Foundry account, both deployments, the workspace, and Application Insights in one shot. Then purge the deleted account, or the quota stays locked up for the next demo. Code goes here (`az group delete`, then `az cognitiveservices account purge`).

Cost note: `gpt-5-mini` is cheap, and Application Insights plus Log Analytics bill per GB ingested with the first 5 GB a month free. Watch ingestion (and consider sampling) if the drill batches get large.

## Architecture

* `main.py`: the Incident Commander orchestrator and entry point. Sets the drill baggage, opens the root span, delegates to the specialists, assembles the incident timeline and suggested mitigation.
* `agents.py`: the three specialist agents, Logs, Metrics, and Runbook.
* `tools.py`: the tools, a mock logs query (with a switchable flaky/rate-limited mode), a mock metrics query, and a runbook lookup.
* `telemetry.py`: the Azure Monitor and Microsoft distro setup, and the shared tracer and meter.
* `data/runbooks.json`: a small, invented runbook catalog (no real company runbooks or proprietary data).
* `data/service-map.json`: an invented service topology and the synthetic logs and metrics the tools read from.
* `queries/anomaly.kql`: the KQL for the anomaly-detection content.
* `pyproject.toml` and `.env.example`: the dependencies and the env vars, including the instrumentation toggles.
* Diagram for `assets/`: the drill as one trace tree (Commander -> specialists -> tools), and the telemetry flowing to Log Analytics where the anomaly query runs.

## Build steps

1. **Project setup and dependencies**: create the project (`uv init`, or a venv and `pip`), add `agent-framework-foundry`, `azure-monitor-opentelemetry`, `microsoft-opentelemetry`, and `azure-identity`, and write the `.env.example` with the env vars and the instrumentation toggles. Exercises the stack. Code goes here.
2. **Configure Azure Monitor OpenTelemetry** (`telemetry.py`): call `configure_azure_monitor()` on the `FoundryChatClient`, so the connection string comes from the Foundry project itself, then `enable_instrumentation()`, and expose `get_tracer()` and `get_meter()` for the rest of the app. Exercises the "telemetry lands in Application Insights" concept. Code goes here.
3. **Build the tools** (`tools.py`): a mock logs query that reads `data/service-map.json` (with a flaky/rate-limited mode flag), a mock metrics query, and a runbook lookup that reads `data/runbooks.json`, each decorated as an Agent Framework tool. Exercises `execute_tool` spans. Code goes here.
4. **Build the three specialist agents** (`agents.py`): Logs, Metrics, and Runbook, each with its own instructions and tools. Exercises the agent set. Code goes here.
5. **Build the Incident Commander orchestrator** (`main.py`): delegate to the specialists, gather their findings, assemble the timeline and mitigation. Exercises fan-out and `agent_to_agent_interaction`. Code goes here.
6. **Propagate context across the crew** (`main.py`): set `incident_id` / `drill_id` / `service` once as baggage, via the Microsoft distro's `BaggageBuilder` or the OpenTelemetry baggage API, and open the root span with `get_tracer().start_as_current_span(...)`, so the whole drill is one trace. Exercises W3C Trace Context and baggage. Code goes here.
7. **Add custom span attributes** (`agents.py` / `tools.py`): `set_attribute` each agent's finding onto its span (suspected cause, matched runbook id, severity). Exercises custom attributes. Code goes here.
8. **Surface the anomaly-detection signals**: make sure per-drill token usage, latency, and tool-call volume land in Application Insights, whether from the framework's own `gen_ai.client.token.usage` and `gen_ai.client.operation.duration` metrics or from counters of your own. Exercises the telemetry signals. Code goes here.
9. **Add the rogue path** (`tools.py`): a switch that makes the logs tool rate-limit and error, so the Logs agent retries and spikes tool-call volume and latency. Exercises the anomaly to detect. Code goes here.
10. **Write the anomaly KQL** (`queries/anomaly.kql`): `make-series` over the drill metrics, then `series_decompose_anomalies()` on token usage and latency, then a tuned version adjusting threshold and seasonality. Optionally a log alert on the result. Exercises KQL anomaly detection. Code goes here.

## Snippet map

Each snippet name matches a `<!-- demo: <snippet name> -->` marker in the blog posts and video scripts:

* **project setup and dependencies** (from `pyproject.toml` / `.env.example`) fills the marker in Post A "Building our observable multi-agent system" and Video A "Demo: instrument the system".
* **configure Azure Monitor OpenTelemetry** (from `telemetry.py`) fills the marker in Post A "Building our observable multi-agent system" and Video A "Demo: instrument the system".
* **instrument the multi-agent workflow with context propagation** (from `main.py`) fills the marker in Post A "Building our observable multi-agent system" and Video A "Demo: instrument the system".
* **custom span attributes for agent decisions and tool calls** (from `agents.py` / `tools.py`) fills the marker in Post A "Building our observable multi-agent system" and Video A "Demo: instrument the system".
* **make-series over agent telemetry** (from `queries/anomaly.kql`) fills the marker in Post B "Building our anomaly queries" and Video B "Demo: build the anomaly query".
* **series_decompose_anomalies on token usage and latency** (from `queries/anomaly.kql`) fills the marker in Post B "Building our anomaly queries" and Video B "Demo: build the anomaly query".
* **tuning thresholds and seasonality** (from `queries/anomaly.kql`) fills the marker in Post B "Building our anomaly queries" and Video B "Demo: tune it".

## Run it

1. `az login`, then set `PROJECT_ENDPOINT`, `APPLICATIONINSIGHTS_CONNECTION_STRING`, `MODEL_DEPLOYMENT_NAME`, `ROUTER_DEPLOYMENT_NAME`, and `ENABLE_INSTRUMENTATION=true`.
2. `uv sync`, or `pip install -r requirements.txt` in a venv.
3. `python main.py "checkout latency spike"`. Working looks like: a console incident timeline and mitigation, and within a few minutes one connected trace for the drill in the Foundry portal / Application Insights, with spans for each agent and tool.
4. Flip the rogue-path switch and run a batch of drills to generate a spike.
5. Run `queries/anomaly.kql` in Log Analytics. Working looks like: `series_decompose_anomalies()` flags the spiked drills with a positive `ad_flag`.

To see the trace without waiting on Azure Monitor while iterating, set `ENABLE_CONSOLE_EXPORTERS=true` for console output, or point `OTEL_EXPORTER_OTLP_ENDPOINT` at a local Aspire Dashboard container.