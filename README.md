# Hybrid RAG on Neo4j

Ask questions about your documents and get answers that are checked against their sources. Searches by meaning, by keywords
and through a knowledge graph, runs on your own computer, and refuses when the documents do not hold the answer.

- **Documents:** PDF and scans, Word, Excel, PowerPoint, images, HTML, XML, JSON, CSV, code and ZIP archives. Tables stay tables.
- **Retrieval:** vector, BM25, literal and graph search with fusion, reranking and multi-hop questions. 14 chunking strategies.
- **Answers:** every claim cites exact characters of its source and is checked for meaning, numbers and contradictions.
- **Retrieval Debugger:** see what each method found, how reranking changed the order, what reached the model and which claims failed.
- **Evaluation:** edit question sets, compare setups side by side and keep every run.
- **Storage:** everything lives in Neo4j, including files, indexes, traces and results.

> **Work in progress.** Extraction, chunking, retrieval, verification, the interface and the evaluation platform are written and
> covered by tests. Still open: final benchmark results, a complete run of the end-to-end API tests after the latest changes, and
> the Docker image, which has not been built yet.

## Start

You need Docker and [uv](https://docs.astral.sh/uv/). [Ollama](https://ollama.com) is optional.

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

Then open http://127.0.0.1:8100. The first start downloads about 600 MB of models.

Everything in Docker instead, which also adds support for old `.doc` and `.ppt` files:

```
docker compose --profile app up -d --build
```

## Answer modes

| Mode | Needs | Notes |
|---|---|---|
| Quote the sources | nothing | Fast. Finds the exact sentence or calculates from a table. |
| Local LLM | Ollama | Writes sentences. Slow without a graphics card. |
| Claude | `ant auth login` or `ANTHROPIC_API_KEY` ([CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart)) | Sends the question and retrieved passages to Anthropic. |

Image descriptions are off until you pick an Ollama vision model in Settings. Text in images is always read with OCR.

<!-- results -->

## Logs and traces

- **Debugger** in the app, or "Inspect how this was found" under any answer.
- **Observability** in the app shows stage timings, failures, jobs and logs.
- `logs/app.jsonl` holds one JSON object per line with request, trace and span ids. It never holds question or document text.
- Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send the same spans to any OpenTelemetry backend.
- Neo4j Browser: http://127.0.0.1:7474, user `neo4j`, password `hybridrag-local` unless you set `NEO4J_PASSWORD`.

## Tests

Database tests run against a separate throwaway database and never touch your documents.

```
docker compose -p hybrid-rag-test -f docker-compose.test.yml up -d
.venv/Scripts/python -m pytest -q
.venv/Scripts/python -m app.evaluate --split test
```

## Limits

- The app has no login. Keep it on localhost.
- OCR reads English. Set `OCR_REC_MODEL` to another PP-OCR model for other languages.
- Tables in scans need visible lines. Tables without lines are read as text.
- Names and codes are found with rules made for English.
- The checks make unsupported claims rare, not impossible. Open the source before relying on an important answer.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
