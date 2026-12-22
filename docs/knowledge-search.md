# Knowledge search: how it ranks and how it is measured

Since 0.103.0. Code: `aegis/rag/store.py` (`search`), `wortsuche.py` (keywords), `nachsortieren.py` (reranker),
`messen.py` + `messset.py` (measurement).

## Numbers

The bundled test set is an invented company: 40 documents in three knowledge bases that are easy to mix up on purpose
(three office rules, four rental contracts, old and new price lists), 84 questions (paraphrased, compounds, IDs, typing
errors, English) and 28 control questions that were written after all weights had been set.

| Embedding model | Search | Right passage first | among first 3 | among first 6 | MRR |
|---|---|---|---|---|---|
| Qwen3-Embedding 0.6B | up to 0.102 | 51.2 % | 81.0 % | 91.7 % | 0.679 |
| Qwen3-Embedding 0.6B | **since 0.103** | **88.1 %** | **100 %** | **100 %** | **0.936** |
| simple vectors, no model | up to 0.102 | 40.5 % | 59.5 % | 65.5 % | 0.509 |
| simple vectors, no model | **since 0.103** | **67.9 %** | **75.0 %** | **79.8 %** | **0.726** |
| none (mode “Keyword”) | up to 0.102 | 29.8 % | 54.8 % | 60.7 % | 0.418 |
| none (mode “Keyword”) | **since 0.103** | **60.7 %** | **73.8 %** | **79.8 %** | **0.679** |

Control questions with Qwen3-Embedding 0.6B: 60.7 % → 85.7 % first, MRR 0.748 → 0.909. Measured with the real model in
Ollama 0.40. `mistral-embed` could not be measured (no access to the API in the test environment).

Measure again after every change to the search:

```
python -m aegis.rag.messen                                     # no AI, half a second
python -m aegis.rag.messen --modell qwen3-embedding:0.6b --fehler
```

Never tune the search to the control questions (`CHECK_QUESTIONS`).

The same measurement runs on your own documents, and the search can learn from it: [Search training](search-training.md).

## How a search runs

1. **Candidates** from each knowledge base: the 40 most similar vectors and the 40 best passages of the full-text index.
2. **Keywords in German:** every question word is expanded with the words that really occur in the knowledge base –
   same stem, part of a compound (“Jahresumsatz” → “Umsatz”), related compound (“Mahngebühr” → “Mahnung”) and, only when
   nothing else fits, typing errors. Numbers and IDs are never guessed. No dictionary and no AI involved.
3. **One common ranking.** Similarities are scaled per embedding model (median = 0, best = 1), keywords scored with BM25
   over all searched databases together, then added. Before 0.103 only the *rank* inside each database counted, so the best
   passage of a database that had nothing to do with the question tied with the right one. That was the main reason for
   wrong hits.
4. **Optional: sort again** (Settings → Knowledge or Local AI → “Sort hits again”). A small reranker on an own
   computer reads the ten best passages together with the question. Never runs through an API. If the computer is off or
   it takes longer than 12 seconds, the order from step 3 stays and a note says so.

Qwen3-Embedding gets a short instruction in front of the question (`query_text`); the stored vectors stay valid, nothing
has to be indexed again.

**Is the reranker worth it?** Only a little. With Qwen3-Reranker 0.6B the right passage came first in 93 % instead of 88 %
of the 84 questions, but in 82 % instead of 86 % of the control questions. It costs about 3 seconds per search on four CPU
cores. Therefore it is off by default.

The model must be a version that can write text (its first word is “yes” or “no”). GGUF files converted for llama.cpp’s
`/rerank` interface do not work in Ollama.

Tests: `tests/test_kb_treffer.py`, `node e2e/wissenssuche.mjs` (screenshots 1320–1323).
