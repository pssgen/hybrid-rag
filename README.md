# Hybrid RAG on Neo4j

Upload documents, ask questions, and get answers that show their sources. It runs on your own computer and says so when your
documents do not hold the answer.

- **Nothing to configure.** An orchestrator picks the search for each question, checks the evidence and searches again if it is weak. Each document is split in the way that suits it.
- **Answers you can check.** Every statement points at the exact sentence or table cells it comes from and is checked for meaning, numbers and contradictions.
- **A plain account of the work.** Each answer lists what was done, what was skipped or failed, and what could not be confirmed, taken from the recorded run.
- **Many formats.** PDF and scans, Word, Excel, PowerPoint, images, HTML, XML, JSON, CSV, code and ZIP archives. Tables stay tables, and sums are calculated, not guessed.
- **Any model, or none.** OpenAI, Anthropic, Google, Mistral, Groq, DeepSeek, xAI, OpenRouter, Together, any OpenAI-compatible endpoint, Ollama or LM Studio. Without a model, answers are exact quotes.
- **An Advanced area** with a retrieval debugger, an evaluation platform, tuning and activity logs.

Neo4j stores everything: files, search indexes, the knowledge graph, traces and results.

> **Work in progress.** The orchestrator is still being tuned against the fixed default, final benchmark results are not in yet, and
> the Docker image has not been built yet.

## Start

You need Docker and [uv](https://docs.astral.sh/uv/).

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

Then open http://127.0.0.1:8100. The first start downloads about 600 MB of small models for search and checking.

To run everything in Docker instead, which also adds support for old `.doc` and `.ppt` files:

```
docker compose --profile app up -d --build
```

## Connect a model

Open **Model**, choose a provider, paste your key and press **Save and test**. Keys go into the credential store of your
operating system. They are never written to the repository, the database, the logs or any response. In Docker, where there is no
credential store, a key lasts until restart, or can be set as an environment variable such as `OPENAI_API_KEY`.

With an online provider, your question and the passages found are sent to it. Everything else stays on your computer.

<!-- results -->

## Logs and traces

- **Advanced, Debugger** replays any question: what each method found, how reranking changed the order, which passages were used and which statements failed their checks. Every answer links to its own entry.
- **Advanced, Activity** shows the speed of each step, recent operations and the log.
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

## Develop the interface

The interface uses React, Tailwind and [shadcn/ui](https://ui.shadcn.com). Its source is in `web/`, and the build in `static/` is committed, so running the app does not need Node.

```
cd web && npm install
npm run dev      # with the app running on port 8100
npm run build    # writes to static/
```

## Limits

- The app has no login. Keep it on localhost.
- OCR reads English. Set `OCR_REC_MODEL` to another PP-OCR model for other languages.
- Tables in scans need visible lines. Tables without lines are read as text.
- Names and codes are found with rules made for English.
- The checks make unsupported claims rare, not impossible. Open the source before relying on an important answer.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
