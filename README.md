<p align="center">
  <img src="assets/hero_banner.jpg" alt="Supply-Chain Resilience GraphRAG Hero Banner" width="100%" />
</p>

<h1 align="center">Knowledge Graph &amp; LLM Decision Support for Supply-Chain Resilience</h1>

<p align="center">
  <em>Evaluating GraphRAG supplier recommendations for <strong>factual precision</strong>, <strong>decision provenance</strong>, and <strong>operational utility</strong> — an MSc research case study on Dyson's US inbound supply chain.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.13-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/Neo4j-5%2B-008CC1?style=flat-square&logo=neo4j&logoColor=white" alt="Neo4j 5+" />
  <img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React%2019-TypeScript%20%2B%20Vite-61DAFB?style=flat-square&logo=react&logoColor=black" alt="React 19" />
  <img src="https://img.shields.io/badge/LLMs-GPT--5.2%20%7C%20Claude%20Sonnet%205.5%20%7C%20DeepSeek%20V4%20Pro-6D28D9?style=flat-square" alt="Evaluated Models" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22C55E?style=flat-square" alt="MIT License" /></a>
</p>

---

## Overview

Supply-chain procurement teams increasingly look to Large Language Models (LLMs) to synthesise disruption risks across multi-tier supplier networks. Without structured grounding, however, LLMs struggle with temporal cutoffs, entity relationships, and verifiable citations.

This project pairs a **Neo4j knowledge graph** of US customs shipment records (478 inbound Dyson shipments spanning January 2025 to September 2026) with a **deterministic, point-in-time risk evidence engine** (110 curated, dated evidence records across 18 risk categories). A full-stack web application allows analysts to explore the network, query it in plain English (**Ask the Graph**), and generate cited supplier recommendations for a parts list or procurement question on any historical **as-of date** (**Risk Assessment**). Every claim must cite a graph figure or evidence ID; citations are verified automatically and flagged—never silently corrected—so model failures remain transparent for evaluation.

---

## System Architecture

<p align="center">
  <img src="assets/architecture_diagram.jpg" alt="GraphRAG Supply-Chain Decision Support Architecture" width="100%" />
</p>

| Component | Role |
|---|---|
| **Neo4j Knowledge Graph** | Read-only graph of suppliers, parent companies, shipments, HS-code products (with 1536-dim OpenAI embeddings), exit/entry ports, carriers, vessels, and buyers. |
| **Risk Evidence Engine** (`supplier_risk_engine/`) | Deterministic, zero-LLM store of ~110 dated evidence records across 18 risk types (tariffs, port disruption, natural hazards, financial distress, chokepoints, etc.). Matches records to suppliers by country, parent company, ports, and carriers, returning only what was known on or before the requested `as_of_date`. |
| **Ask the Graph** | Text-to-Cypher pipeline: generates a Cypher query, enforces read-only and schema safety checks, executes with one automatic retry, and synthesises an answer strictly from returned rows. |
| **Risk Assessment** | Two-stage GraphRAG pipeline: retrieves candidate suppliers via vector search (for parts lists) or validated Cypher (for natural-language queries), builds date-filtered exposure profiles, fetches point-in-time risk evidence, and produces a cited, ranked supplier recommendation. |
| **Reproducible Evaluation** | Every run saves a full JSON trace (prompts, raw/parsed outputs, citation checks, retries, token usage) consumed offline by the evaluation notebooks. |

---

## Case Study & Knowledge Graph

The case study models Dyson's top 10 US-bound manufacturing suppliers across Malaysia and the Philippines, consolidating them into 8 parent corporate groups (revealing hidden concentration such as **HI-P International** and **V.S. Industry Berhad** operating multiple plants).

<p align="center">
  <img src="jupyter_notebooks/images/top_10_dyson_suppliers.jpeg" alt="Dyson Top 10 Suppliers and Parent Companies" width="100%" />
</p>

### Graph Schema & Sample Subgraph

Each customs shipment connects a supplier (and its parent company) to its buyer, HS-code product, departure and arrival ports, ocean carrier, and vessel.

<table>
  <tr>
    <td width="46%" align="center">
      <img src="jupyter_notebooks/images/graph_scheme.jpeg" alt="Neo4j Knowledge Graph Schema" width="100%" />
      <br /><sub><strong>Graph Schema:</strong> 9 node types and 8 directed relationship types.</sub>
    </td>
    <td width="54%" align="center">
      <img src="jupyter_notebooks/images/dyson_graph.png" alt="Live Neo4j Subgraph Example" width="100%" />
      <br /><sub><strong>Sample Subgraph:</strong> A single shipment linking Flextronics (FLEX LTD.), Port Klang, Los Angeles, DHL Express, CMA CGM Amazon, HS 850870, and Dyson Inc.</sub>
    </td>
  </tr>
</table>

---

## Interactive Web Application

Built with **FastAPI** and **React 19 + TypeScript + Tailwind + ECharts + Cytoscape.js**, the interface exposes five views:

- **Home:** Headline KPIs, interactive Pacific-centred shipping route map (toggleable between direct supplier arcs and port-to-port sea lanes), and monthly shipment volumes.
- **Graph Explorer:** Interactive Cytoscape.js graph centred on Dyson's suppliers with on-demand neighbour expansion, date/node-type filters, and shareable URL state.
- **Ask the Graph:** Plain-English Q&A streaming each pipeline stage (generated Cypher, safety check, retry, returned rows, and grounded answer).
- **Risk Assessment:** Parts-list or natural-language risk evaluation with an as-of date picker, model arm selector, citation verification badges, and run history.
- **Risk Library:** Searchable, filterable drill-down across all 18 risk categories and dated evidence records.

<p align="center">
  <img src="jupyter_notebooks/images/ports.png" alt="Interactive Web App Pacific Shipping Routes Map" width="100%" />
  <br /><sub><strong>Home View:</strong> Pacific-centred maritime route map and supplier shipment breakdown.</sub>
</p>

---

## Two-Path GraphRAG Retrieval Pipeline

To support both structured procurement bills of materials and open-ended analyst questions without leaking future information, Stage 1 routes inputs through two deterministic, date-filtered paths before Stage 2 risk ranking:

<p align="center">
  <img src="jupyter_notebooks/images/risk_assessment.jpeg" alt="Two-Path Stage 1 Retrieval Engine" width="100%" />
</p>

For free-text part descriptions, OpenAI `text-embedding-3-small` vectors are scored against Neo4j `Product` nodes using scaled cosine similarity $(1 + \cos \theta)/2$ with a calibrated threshold gate of `>= 0.69` (calibrated on 27 non-evaluation phrases). Items below threshold abstain cleanly with no LLM call.

<p align="center">
  <img src="jupyter_notebooks/images/retrieval_parts.jpeg" alt="Vector Embedding and Cosine Similarity Threshold Gate" width="100%" />
</p>

---

## Evaluation Framework & Key Results

<p align="center">
  <img src="assets/evaluation_framework.jpg" alt="Three-Dimension GraphRAG Evaluation Framework" width="100%" />
</p>

Three frontier model arms—**M1** (`gpt-5.2`), **M2** (`claude-sonnet-5-5`, thinking off, JSON-schema structured output), and **M3** (`deepseek-v4-pro`, thinking off)—were evaluated across **45 gold-set queries** (32 in-scope: 12 parts-list + 20 natural-language questions; 13 out-of-scope refusal tests), plus a 20-query **Graph-On vs. Graph-Off ablation** on M1. Blind outputs (`R01`–`R115`) were scored by a human rater and an independent blind LLM second rater (`gemini-3.6-flash`).

### 1. Factual Precision & Decision Provenance Summary

| Dimension & Metric | M1 (`gpt-5.2`) | M2 (`claude-sonnet-5-5`) | M3 (`deepseek-v4-pro`) |
|---|---|---|---|
| **FC1** Pooled verified citations *(runs with 0 fabricated IDs)* | **99.0%** *(27/31)* | 97.6% *(24/31)* | 98.9% *(26/29)* |
| **FC2** Claim-to-source support *(human sample, n=38–40)* | 92% *(37/40)* | 92% *(35/38)* | **98%** *(39/40)* |
| **FC3** Out-of-scope refusal rate *(n=13)* | **85%** *(11/13)* | 69% *(9/13)* | **85%** *(11/13)* |
| **DP1** Text-to-Cypher exact match after retry *(n=20)* | 50% *(10/20)* | **70%** *(14/20)* | 60% *(12/20)* |
| **DP2** Uncited claims *(pooled)* / Wrong-scope citations | 0.5% / 2.8% | **0.0%** / 1.7% | 7.2% / **0.4%** |
| **DP3** Ranking deciding-factor consistency *(n=20)* | 70% *(14/20)* | **85%** *(17/20)* | **85%** *(17/20)* |
| **OU1** Blind usefulness: Completeness / Accuracy / Insightfulness *(1–5 mean)* | 4.0 / 3.8 / 3.3 | **4.3 / 4.0 / 3.9** | 4.1 / 3.4 / 3.1 |

> **Vector retrieval (DP1, parts list):** At the `>= 0.69` gate, free-text part matching achieved **80% precision** (8/10) and **42% recall** (8/19), with 3/8 colloquial phrases abstaining cleanly rather than forcing spurious matches.

<p align="center">
  <img src="jupyter_notebooks/outputs/fig04_dp1_cypher_accuracy.png" alt="DP1 Text-to-Cypher Exact Execution Accuracy" width="90%" />
  <br /><sub><strong>Figure — DP1 Cypher Accuracy:</strong> Exact supplier-set match rate on 20 natural-language procurement questions (first attempt vs. after one automatic retry, 95% Wilson CI).</sub>
</p>

### 2. Knowledge Graph Grounding Ablation (OU2) & Rater Agreement

Switching off the knowledge graph (`ASSESS_GRAPH_OFF=1`, giving the LLM only country-level risk evidence) reveals large, statistically significant gains from graph grounding on **Relevance (+2.90)**, **Completeness (+2.50)**, **Actionability (+2.45)**, and **Insightfulness (+2.15)** (all $p < 0.001$), with no loss in accuracy ($p = 0.218$).

<p align="center">
  <img src="jupyter_notebooks/outputs/fig08_ou2_and_agreement.png" alt="OU2 Knowledge Graph Grounding Effect and Human vs LLM Agreement" width="100%" />
  <br /><sub><strong>Figure — OU2 &amp; Rater Agreement:</strong> (A) Paired difference between Graph-On and Graph-Off on M1 (n=20, 95% t-interval). (B) Exact agreement and weighted κ between the human rater and blind LLM second rater (<code>gemini-3.6-flash</code>): strong on evidence-bound claim verification (96%, κ<sub>w</sub> = 0.93), weaker on holistic rubric criteria (34–58%).</sub>
</p>

---

## Repository Layout

| Path | Description |
|---|---|
| `assets/` | Architecture, evaluation framework, and hero illustrations for this README |
| `jupyter_notebooks/` | End-to-end research notebooks: `01_data_preparation.ipynb`, `02_data_exploration.ipynb`, `03_llm_judge.ipynb`, `04_evaluation.ipynb`, plus `images/` and final `outputs/` tables/figures |
| `neo4j_base/` | Neo4j database dump (`neo4j-2026-10-29T13-08-21.dump`), Data Importer blueprint, and `update_embeddings.py` |
| `supplier_risk_engine/` | Point-in-time risk evidence engine, 18-category dated JSON evidence database (`risk_evidence/database/`), CLI, example payloads, and unit tests |
| `webapp/backend/` | FastAPI server: graph/home/evidence/product APIs, `ask/` (Text-to-Cypher SSE pipeline), `pipeline/` (Risk Assessment GraphRAG pipeline), `reference/` (map coordinates & product catalogue), and tests |
| `webapp/frontend/` | React 19 + Vite + TypeScript UI (Tailwind v4, shadcn/ui, ECharts, Cytoscape.js) |
| `evaluation/` | Gold-set CSVs (`assess_sample.csv`, `expected_products.csv`, `embedding_calibration.csv`), batch evaluation runner, blind labelling sheet generator, and `labelling/` artefacts |
| `langchain/` | Early exploratory prototypes (not used by the web app) |

> **Note on raw data & run traces:** `data/` (raw/processed ImportYeti customs CSVs/JSONs) and `runs/` (saved assessment JSON traces) are git-ignored and kept locally. The Neo4j dump in `neo4j_base/` provides the complete graph needed to run the application.

---

## Setup & Quickstart

### Prerequisites
- **Python 3.13**, **Node.js 20+**, **Neo4j 5+**, and an **OpenAI API key** (plus optional Anthropic / DeepSeek keys for multi-arm evaluation).

### 1. Install dependencies
```bash
python3.13 -m venv .venv
.venv/bin/pip install -r requirements.txt
cd webapp/frontend && npm install
```

### 2. Configure `.env`
Create a `.env` file in the repository root:

| Variable | Purpose |
|---|---|
| `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE` | Read-only connection to the Neo4j graph |
| `OPENAI_API_KEY` | Default LLM calls (`gpt-5.2`) and `text-embedding-3-small` product embeddings |
| `ANTHROPIC_API_KEY`, `DEEPSEEK_API_KEY` | Optional: required when running M2 (`claude-sonnet-5-5`) or M3 (`deepseek-v4-pro`) |
| `ASK_CYPHER_PROVIDER`, `ASK_CYPHER_MODEL`, `REPORT_PROVIDER`, `REPORT_MODEL` | Optional overrides for provider (`openai`, `anthropic`, `deepseek`, `ollama`) and model |
| `ASSESS_GRAPH_OFF=1` | Optional: disables Neo4j grounding for the country-only baseline ablation |

### 3. Restore Neo4j & embeddings
1. Restore `neo4j_base/neo4j-2026-10-29T13-08-21.dump` into your Neo4j 5+ instance (includes manually curated `ParentCompany` nodes and `SUBSIDIARY_OF` links).
2. Populate any missing `Product.embedding` vectors (`text-embedding-3-small`, 1536-dim cosine):
```bash
.venv/bin/python neo4j_base/update_embeddings.py
```

### 4. Run the web application
```bash
# Terminal 1 — FastAPI backend (http://localhost:8000, OpenAPI docs at /docs)
cd webapp/backend && npm start

# Terminal 2 — React frontend dev server (http://localhost:5173)
cd webapp/frontend && npm run dev
```
For a single-process demo, build the frontend once (`cd webapp/frontend && npm run build`) and restart the backend; FastAPI then serves the compiled UI directly at `http://localhost:8000`.

### 5. Run the Risk Evidence Engine CLI, Evaluation, & Tests
```bash
# Standalone risk evidence engine
.venv/bin/python -m supplier_risk_engine describe
.venv/bin/python -m supplier_risk_engine query supplier_risk_engine/examples/payloads/<payload>.json

# Evaluation verification & batch runner
.venv/bin/python -m evaluation.check_gold_set
.venv/bin/python -m evaluation.run_batch --arm M1 --set main --dry-run

# Unit tests (no paid LLM calls; graph tests skip gracefully if Neo4j is unreachable)
.venv/bin/python -m unittest discover -s webapp/backend/tests -t .
.venv/bin/python -m unittest discover -s supplier_risk_engine/tests -t .
```

---

## Known Data Limitations

- **Track record reflects volume and recency only:** US customs manifests capture completed arrivals; late, partial, or rejected deliveries are not observed.
- **Noisy HS-code declarations:** Customs HS codes are occasionally misdeclared and product descriptions vary in specificity; each `Product` node aggregates by HS code.
- **Source entity resolution preserved:** Supplier names follow customs filings as reported (e.g. one Hi-P facility appears under two spelling variants, unified at the `ParentCompany` level).
- **Country-level evidence granularity:** Risk evidence records link to suppliers by country, parent company, ports, and carriers rather than internal supplier IDs, so country-wide events remain intentionally broad.

---

## License

This project is licensed under the [MIT License](LICENSE).
