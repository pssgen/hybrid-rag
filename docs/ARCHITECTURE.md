# Architecture

## What the audit of the first version found

| Finding | Effect | Change |
|---|---|---|
| Files were read as plain text | Table columns lost, scans and Office files rejected | Typed blocks with page, section and position (`app/extraction`) |
| Uploaded files were not stored | Nothing could be processed again | File bytes kept in Neo4j |
| Chunks were the only record of a document | Changing the chunking meant starting over | Document model and chunks are separate; one index per chunking setup |
| A citation passed if its quote existed and the topic was similar | "is led by" and "is not led by" both passed | Entailment model, number and unit checks, exact spans |
| Refusal depended on one reranker score | Half of the unanswerable questions got an answer | Answerability model, identifier check, coverage, calibrated confidence |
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
  facts.py        properties of things: questions, stated values, comparisons
  tableqa.py      calculations on table cells
  providers.py    model providers and key storage
  generation.py   answers: quoted or written by a model
  verification.py claim checks, conflicts, evidence sufficiency
  pipeline.py     one search and answer attempt, confidence, provenance
  assistant.py    one chat message from start to finish
  conversation.py what kind of message it is, small talk, rewording and its checks
  agents.py       agents and stored chats
  orchestrator.py picks a strategy per question, checks the result, retries
  account.py      the plain-language account, built from the trace
  evaluate.py     datasets, metrics, experiments, calibration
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
(RetrievalRun)-[:PRODUCED]->(Claim)-[:CITES {quote, doc_start, doc_end}]->(Chunk)
(Dataset)-[:HAS_CASE]->(Case)      (Dataset)-[:HAS_RUN]->(EvalRun)
(Job) (Trace) (Settings) (Agent) (Chat)
```

Two things from the original wish list were left out of the graph on purpose:

- **Concept nodes.** Without a language model they would only repeat section titles. Sections and entities cover that.
- **A Citation node.** A citation is exactly one link between a claim and a passage, so it is the `CITES` relationship.

Each profile's chunks carry their own label, for example `Chunk_b48a7c9b7731`, with their own vector and full-text
indexes. Comparing two strategies therefore never mixes their passages, and filters run inside the search.

## Messages, agents and grounding

Every chat message is first sorted by rules: small talk, a request to change the last answer, a question, or something unclear.
Only questions reach the documents. Follow-ups are turned into complete questions; if "it" can mean two things, both are tried.
When the rules cannot resolve a reference, a connected model may rewrite the question, but not add names or numbers.

An agent's system prompt never reaches the step that finds and verifies facts. It is used in a second step that words statements
which already passed their checks, and that wording is checked again: same numbers, same sources, no new names, no
contradiction. If it fails, the plain answer is shown and the account says so. That is why no prompt can switch grounding off.

If a statement of the model fails its check but the built-in reader knows the sentence that answers the question, that sentence is quoted.

## The orchestrator

It uses rules, not a language model, so it is fast, repeatable, and can state the reason for each choice.

| Question | Strategy |
|---|---|
| Depends on another fact ("the team that built X") | Find that fact first, then ask again with it |
| Has several parts or compares things | Search each part on its own |
| Its words match table columns | Calculate from the cells instead of quoting text |
| Asks why or how | Keep more text |
| Anything else | One direct search |

All strategies use every search method with the same weights. Different weights per kind of question and a
separate search of tables were measured; they made results worse and were removed.

If the evidence or the answer is weak, the search is widened with related words. With a connected model, a second and wider
search follows that also rephrases the question; without one this rescued nothing when measured, so it is skipped. An answer found only that way needs higher confidence, because
longer searches also find more wrong answers. If a code in the question occurs nowhere, it stops at once. A connected model is
only called when the evidence is good enough or no other search is left, and if the call fails the sources are quoted instead.

Splitting works the same way: source code by function, tables by row, slides by page, documents with headings by section, and
long plain text as small passages with their surroundings.

## How one attempt works

1. Resolve follow-ups, split compound questions, find names and codes.
2. Run each search method. Fuse the rankings and rerank them.
3. If the question is nested ("the team that built X"), answer the inner part first and search again with that answer.
4. Remove repeats, swap small passages for their parents, and fill the context up to a token limit.
5. Check whether the evidence is sufficient. If not, search once more with expanded terms and keep that only if it helped.
6. Break the question into thing, property and unit. Accept an answer only from a clause that states this property for this thing; an
   unknown property has to be named in the text, otherwise the question is refused. To know what a clause is about, each passage is
   read in order: "It" continues with the last subject, while "The platform is 61 metres long" says nothing about the train. Compare things by calculation, and only when every
   one of them has a value. Totals and baskets ("two adult tickets and one child ticket") follow the same rule. The same check applies to statements written by a model. Calculate from table cells when the question clearly matches rows and columns. Otherwise quote, or ask the connected model.
7. Check every claim: source, quote, numbers and units, entailment. Claims that fail are withheld.
8. Look for other passages that contradict a verified claim, and show them.
9. Estimate confidence and refuse below the minimum.
