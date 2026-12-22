# Search quality: test questions, measurement and training per knowledge base

Since 0.126.0. Page: Knowledge → a knowledge base → “Search quality” (administrators only). Code: `aegis/rag/suchtraining.py`
(questions, measurement, training), `suchanpassung.py` (the learned part), `messen.py` (the measurement itself).

## Test questions

A test question belongs to the passage that answers it.

- **Your own:** type a question, search, tap the right passage. The first twelve count for control, later ones are split
  like the others.
- **Written by a model:** it reads passages of the knowledge base, taking one per document in turn, and writes up to five
  questions for each. About a third of the passages is set aside for control.

The questions are stored in the encrypted file of the knowledge base, disappear with their document and travel to the other
devices with the sync. Passages of a knowledge base that is **local only** are read only by a model on your own computers.

**Measurement** runs the real search and counts where the right passage appears: first, among the first 3, among the first 6.
Questions whose passage is not among the first 3 are marked in the list.

## What is trained

The embedding model itself stays as it is. Two small parts learn behind it (`suchanpassung.py`):

1. **Adapter for the question.** `q' = q + U·(V·q)`, rank 32, trained with the contrastive loss that embedding models are
   trained with: the right passage against all others of the knowledge base.
2. **Small reranker.** A linear model over similarity, keywords, title, closeness of the words, literal match and length.
   It is trained on pairs “right passage above wrong one”.

Why not change the weights of the embedding model? Then every document would have to be indexed again on every device, it
would need a computer with a graphics card, and models behind an API could not be trained at all. The adapter takes seconds
to minutes on a CPU, works with every embedding model and can be switched off at any time.

## When the result is used

1. Cross-validation inside the practice questions decides how strongly each part may act. “Change nothing” is one of the
   choices.
2. The control questions, whose passages the training has never seen, are searched before and after.
3. What was learned is switched on only if more of them moved up than down by more than luck (sign test, at most 10 %) and
   no fewer are among the first 3.

At least 30 practice and 12 control questions are needed. After a change of the embedding model the learned part is ignored
until the next training.

## Measured

With the real Qwen3-Embedding 0.6B in Ollama, complete search as in the chat:

| Control questions | Right passage first | among first 3 | MRR | Result |
|---|---|---|---|---|
| 446 questions written by people, 240 Wikipedia passages (German part of XQuAD), 735 for practice | 91.9 % → 92.6 % | 98.2 % → 98.7 % | 0.951 → 0.955 | 10 up, 3 down: switched on |
| the same with simple vectors, no model | 84.3 % → 85.9 % | 95.7 % → 96.2 % | 0.902 → 0.910 | 19 up, 13 down: not switched on |
| 106 questions a real Qwen3 4B wrote about the bundled test set, three knowledge bases | 88–94 % | 98–100 % | 0.94–0.96 | nothing better found, nothing switched on |

So the gain is **small where the search is good already**, and in these runs it came from the small reranker alone. More is to
be expected where a knowledge base is asked about in words its documents do not use. That has not been measured yet, and
neither has any embedding model behind an API.

**Compared with real fine-tuning.** On the vectors alone, without keywords, a LoRA training of Qwen3-Embedding (rank 16, one
pass over 238 questions of the model, over four minutes on four CPU cores) moved the 28 control questions of the test set from
71 % to 79 % in first place (MRR 0.81 → 0.85). The adapter reached 75–79 % (MRR 0.85–0.87) in about one second, there with the
84 questions of the test set as practice. With so few questions the two are level, so Ægis uses the one that needs no
graphics card and no new index.

## In the chat and in Telegram

The tool `search_quality` shows the state, writes questions, measures, trains and switches the learned part on or off
(administrators only). `/status` shows the progress.

Tests: `tests/test_suchtraining.py`, `tests/test_sync.py`, `node e2e/suchqualitaet.mjs` (screenshots 1328–1331; the
numbers in the screenshots come from a simulated embedding model with a deliberate fault).
