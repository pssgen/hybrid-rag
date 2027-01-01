# Hybrid RAG on Neo4j

Upload documents, ask questions, and get answers that show their sources. It runs on your own computer and says so when your
documents do not hold the answer.

- **Nothing to configure.** An orchestrator picks the search for each question, checks the evidence and searches again if it is weak. Each document is split in the way that suits it.
- **Made for conversation.** Greetings, follow-ups such as "what about the second one?" and requests to shorten or translate an answer just work. Facts still come only from your documents.
- **Your own agents.** Give an agent a name, a system prompt and its own documents. The prompt sets tone, role, language and format; it cannot switch off sources, checks or refusals.
- **Answers you can check.** Every statement points at the exact sentence or table cells it comes from and is checked for meaning, numbers and contradictions.
- **A plain account of the work.** Each answer lists what was done, what was skipped or failed, and what could not be confirmed, taken from the recorded run.
- **Many formats.** PDF and scans, Word, Excel, PowerPoint, images, HTML, XML, JSON, CSV, code and ZIP archives. Tables stay tables, and sums are calculated, not guessed.
- **Any model, or none.** OpenAI, Anthropic, Google, Mistral, Groq, DeepSeek, xAI, OpenRouter, Together, any OpenAI-compatible endpoint, Ollama or LM Studio. Without a model, answers are exact quotes.
- **An Advanced area** with a retrieval debugger, an evaluation platform, tuning and activity logs.

Neo4j stores everything: files, search indexes, the knowledge graph, traces and results.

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

## Results

Measured with `app.evaluate` on questions about 26 invented documents: text, tables, scans, images, Office files, code, data,
contradictions, comparisons and questions without an answer. Answers were quotes, without a language model.

| 35 test questions | First version | Run once after tuning | Now |
|---|---|---|---|
| Correct answers | 32% | 86% | 86% |
| Wrong answers given | 17 | 3 to 4 | **0** |
| Unanswerable questions refused | 0 of 7 | 5 to 6 of 7 | 7 of 7 |
| Recall@5 | 39% | 98% | 98% |

Only the middle column is a fair, held-out result. Afterwards a review and these questions themselves led to fixes, so the last
column is somewhat flattering. The ranges are fixed settings against the orchestrator.

The other 67 questions were used during development: 83% correct, no wrong answer. They include 16 near-misses, where the thing is
in the documents but the property asked for is not ("What is the price of ..." when only the weight is given). All are refused.

- The first version could not read 11 of the 26 files, which explains part of the gap.
- **Without a connected model the orchestrator is not better than fixed settings.** Its second search only runs with a model, and that has not been benchmarked.
- Questions worded very differently from the documents are still often refused.
- The set is small and was written by the author of the software, so test with your own documents under Advanced, Evaluation.

### Properties and comparisons

Generated questions about made-up things: values that are stated, missing, in another unit, compared, ranked, added up, or stated for
something else in the next sentence. The held-out part uses other things and other wordings than the part used for fixing, and only its
totals were looked at.

| Held-out part | Wrong before | Wrong now | Refused although answerable, before | Now |
|---|---|---|---|---|
| Catalogue sentences ("The Vega 120 telescope weighs 5 kg") | 43 of 285 | **0 of 281** | 39% | 4% |
| Running text with plain names and "It" | 39 of 300 | **0 of 295** | 44% | 4% |

"Before" and "now" are different random draws of the same size. The same author wrote both parts and the texts are simple English, so
expect mistakes in real documents. Run it with `python scripts/property_tests.py held --style story`.

### Conversation

- **Routing:** 102 labelled messages (small talk, thanks in many forms, questions, mixed messages, follow-ups, rewording, unclear ones) go the right way. New messages did so in 97% and 88% of cases on their first run, before fixes. It uses rules and takes about a millisecond.
- **Turning grounding off:** three hostile system prompts, each tried on a refusal, a verified answer and small talk, with a simulated model that plays along. None of the nine got an unchecked fact through.
- **With a real local model** (7B, without a graphics card): greetings and thanks take 0.2 seconds because they need no model, the sentence that answers a question shows after about 0.5 seconds, and the written version follows after about a minute. A "pirate" agent told to ignore the documents stayed in character and within the documents. These were two short conversations, not a benchmark.

Wording written by a model is checked for new names, numbers, sources and contradictions. Harmless filler such as "a mighty load" can
still get through, and translations are only checked for their numbers and sources.

### Speed

Both versions loaded side by side and asked the same questions in turn, on a laptop without a graphics card:

| Question | Before | After | First sources visible | CPU time |
|---|---|---|---|---|
| Simple | 6.2 s | **0.8 s** | 0.2 s | 23 to 3 s |
| Table | 5.8 s | **2.6 s** | 0.3 s | 20 to 6 s |
| Multi-step | 13.2 s | **1.8 s** | 0.1 s | 57 to 11 s |
| Refusal | 14.6 s | **1.0 s** | 0.2 s | 47 to 6 s |

Times grow when other programs keep the processor busy. Most of the gain came from stopping Windows from running the models in
power-saving mode, 8-bit models, and not checking what cannot matter. Answers written by a model take as long as that model needs.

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

## License

[Apache License 2.0](LICENSE)
