# Architecture

## What the audit of the first version found

| Finding | Effect | Change |
|---|---|---|
| Files were read as plain text | Table columns lost, scans and Office files rejected | Typed blocks with page, section and position (`app/extraction`) |
| Uploaded files were not stored | Nothing could be processed again | File bytes kept in Neo4j |
| Chunks were the only record of a document | Changing the chunking meant starting over | Document model and chunks are separate; one index per chunking setup |
| A citation passed if the topic was similar | Quotes did not prove the answer | Quotes are looked up word for word, and numbers and names are compared with them |
| Refusal depended on one reranker score | Half of the unanswerable questions got an answer | The model that reads the passages says whether they hold the answer |
| The reranker alone decided the order | One misjudgement removed the right passage | Reranker blended with search rank |
| Multi-hop relied on graph co-occurrence | The second passage ranked low | The inner question is answered first, then the outer one |
| Ingestion ran inside the HTTP request | No progress, no recovery | Job queue in Neo4j with retries and restart recovery |
| No record of how an answer came about | Failures could not be explained | Stored traces and the Retrieval Debugger |
| Models used every CPU core | About three times slower on mixed-core laptops | Limited threads and length-sorted batches |

## Modules

```
app/
  extraction/     file -> ordered blocks (pdf, images + OCR, office, text, code)
  chunking.py     blocks -> spans of the canonical text, 14 strategies
  entities.py     names and codes
  indexing.py     graph writes, one index per chunking setup, migration, deletion
  jobs.py         queue, retries, recovery
  query.py        follow-ups, decomposition, nested questions, expansion terms
  retrieval.py    vector, BM25, literal and graph search, filters, fusion
  reranking.py    cross-encoder, duplicates, diversity
  providers.py    model providers and key storage
  answering.py    the prompt, reading the reply, looking up quotes, numbers and names
  pipeline.py     one question from text to checked answer, and its provenance
  assistant.py    one chat message from start to finish
  conversation.py what kind of message it is, small talk, rewording and its checks
  agents.py       agents and stored chats
  account.py      the plain-language account, built from the trace
  evaluate.py     datasets, metrics, experiments
  observability.py traces, logs, metrics
  main.py         HTTP API
web/              interface source (React, shadcn/ui), built into static/
```

## Graph schema

```
(Document)-[:HAS_FILE]->(File)
(Document)-[:HAS_PAGE]->(Page)
(Document)-[:HAS_SECTION]->(Section)-[:HAS_SUBSECTION]->(Section)
(Document)-[:HAS_TABLE]->(Table)-[:ON_PAGE]->(Page)
(Document)-[:HAS_IMAGE]->(Image)-[:ON_PAGE]->(Page)
(Document)-[:HAS_CHUNK]->(Chunk)-[:CHILD_OF]->(Chunk)
(Chunk)-[:IN_SECTION]->(Section)   (Chunk)-[:FROM_TABLE]->(Table)
(Chunk)-[:MENTIONS]->(Entity)-[:RELATED {docs, weight}]-(Entity)
(Document)-[:INDEXED_IN]->(Profile)
(Question)-[:HAS_RUN]->(RetrievalRun)-[:RETRIEVED {rank, rerank}]->(Chunk)
(RetrievalRun)-[:QUOTES {quote, doc_start, doc_end}]->(Chunk)
(Dataset)-[:HAS_CASE]->(Case)      (Dataset)-[:HAS_RUN]->(EvalRun)
(Job) (Trace) (Settings) (Agent) (Chat)
```

Two things from the original wish list were left out of the graph on purpose:

- **Concept nodes.** Without a language model they would only repeat section titles. Sections and entities cover that.
- **A Citation node.** A citation is exactly one link between an answer and a passage, so it is the `QUOTES` relationship.

Each profile's chunks carry their own label, for example `Chunk_b48a7c9b7731`, with their own vector and full-text
indexes. Comparing two strategies therefore never mixes their passages, and filters run inside the search.

## Messages, agents and grounding

Every chat message is first sorted by rules: small talk, a request to change the last answer, a question, or something unclear.
Only questions reach the documents. Follow-ups are turned into complete questions; if "it" can mean two things, both are tried.
When the rules cannot resolve a reference, the last question
is searched along with the new one, and the model sees the last question and answer.

An agent's system prompt sets tone, role, language and format. It comes first, and the rules that bind the answer to the passages
come after it. A model may still obey a hostile prompt, so what protects the reader is what happens afterwards: quotes are looked
up by the program, sources are always shown, and whatever cannot be confirmed is marked. A prompt cannot switch that off.

## How a question is answered

1. Resolve follow-ups, split compound questions, find names and codes.
2. Run each search method, fuse the rankings and rerank them. The first sources are shown at this point.
3. If the question is nested ("the team that built X"), a small reader names the link, and that name is searched next. It only steers the search.
4. Build the context. If all documents in scope are short, they go in whole and always in the same order, so a local model can keep what
   it has read. Otherwise each passage brings the text around it, so that "it", tables and lists make sense.
5. One model call answers and quotes the words that prove it, or says that the answer is not there. The answer is streamed.
6. The program looks up each quote. Only if none of them is in the passages is the model asked once more.
7. Numbers have to be in the quoted paragraph or table rows, or follow from them by simple arithmetic. Names have to be in the passage.
   A doubt is shown with the answer. It never turns the answer into a refusal.

Without a connected model, or if it fails, the best passages are shown and no answer is claimed.

An earlier version answered with hand-written rules and an entailment model. It was slower, and the same model with one plain line of
instructions gave more right answers, so those parts were removed.

Splitting depends on the document: source code by function, tables by row, slides by page, documents with headings by section, and
long plain text as small passages with their surroundings.
