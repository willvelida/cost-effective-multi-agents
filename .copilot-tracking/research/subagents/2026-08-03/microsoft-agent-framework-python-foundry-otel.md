# Microsoft Agent Framework (Python) + Foundry + OpenTelemetry — Research

Date: 2026-08-03
Status: In-Progress

## Research questions

1. Packages and versions (core, foundry, azure-monitor-opentelemetry, microsoft-opentelemetry, min Python, prerelease status).
2. Foundry chat client (import path, class name, constructor, env vars, async/sync, agent creation + run).
3. Tools (declaration, auto-invocation, span emitted).
4. Observability (module/function names, extras, env vars, App Insights wiring, span names, metric names, tracer/meter source names, `agent_to_agent_interaction`).
5. Context propagation and baggage (`BaggageBuilder` vs plain OTel baggage; baggage → span attributes).
6. Azure Monitor / Log Analytics data model (tables, attribute columns, metrics, `AppGenAIContent`).
7. KQL anomaly detection (`make-series` + `series_decompose_anomalies()`).

## Findings

(in progress)
