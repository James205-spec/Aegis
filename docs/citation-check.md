# Citation check

Since 0.113.0. Code: `aegis/rag/belege.py`, called at the end of every answer in `aegis/agent/runner.py`.

An answer with source marks looks reliable even if the model wrote down a wrong amount. So Ægis compares every sentence that
carries a mark such as [1] with the text of source 1 before the finished answer appears. The text itself is already visible
while it is being written; the marks get their final look when the check is done.

| Mark | Meaning |
|---|---|
| solid | **confirmed** – the statement is in the source |
| dashed | **undecided** – other words, another language, a calculated amount; please read the source |
| red with “!” | **not in the source** – with the reason |

A line below the answer sums this up and lists the sentences that were not confirmed. The wording of an answer is never
changed. Only a wrong source *number* is corrected when another source of the same answer clearly contains the statement.

## Two steps

1. **Fixed rules**, always, without AI, within milliseconds:
   - Does the source exist?
   - Do all numbers, amounts and dates of the sentence stand in the source? “€6,400”, “6400 euros” and “31/3” / “31 March”
     count as equal, number words as well. Numbers from the user's question are allowed.
   - Do the words of the sentence occur close together in the source, in any German word form?
   - Is only one of the two negated (“allowed” / “not allowed”)? Does the number belong to something else in the same
     sentence (“lamps five years, power supplies two”)? Then the sentence stays undecided.
2. **Second look by the model** for what the rules cannot decide. It gets only the sentences and the cited passages. A number
   that is missing in the source cannot be confirmed by the model, at most it becomes “undecided”. If the call fails or takes
   more than 20 seconds, the result of the rules stands. The answer is never lost.

## Setting

Settings → Knowledge → “Check sources” (`citation_check`):

- **auto** (default): rules; with API models the model that wrote the answer decides unclear sentences. If the rules confirm
  everything, there is no extra call. Models on an own computer only get the rules, otherwise the check could take longer than
  the answer.
- **Rules only** (`regeln`). **Thorough** (`genau`): the model reads every sentence again, also a local one. **Off** (`aus`).

“Check closely” below an answer does the close check once. In the chat, “Are the sources right?” does the same (tool
`check_citations`). Telegram names the sentences that are not covered below the list of sources.

## How good are the rules?

Measured with invented documents (`CLAIMS` and `CHECK_CLAIMS` in `aegis/rag/messset.py`), right and wrong statements mixed.
The control statements were written after the rules had been set.

| | right: confirmed | right: undecided | right: **called wrong** | wrong: found | wrong: undecided | wrong: **confirmed** |
|---|---|---|---|---|---|---|
| 44 statements | 14 | 10 | **0** | 7 | 13 | **0** |
| 34 control statements | 13 | 5 | **0** | 3 | 12 | **1** |

The rules are careful on purpose: they rather leave a sentence undecided than accuse a right one. The one mistake in the
control statements: “Paper with customer data belongs in the waste bin” uses only words of a sentence that says the opposite.

With the second look by a small local model (real Qwen3 4B Instruct 2507, 4 bit, several statements per call): of the 42 right
statements in both sets 38 were confirmed and 4 wrongly rejected, of the 36 wrong ones 34 were found. One of the other two is
the paper bin sentence, which the rules had already confirmed. In the other one the price stood in a different price list, so
Ægis moved the mark there. Larger API models were not measured (no API key in the test environment). On four CPU cores one call
took 15 to 25 seconds, on a graphics card a fraction of that. That is why local models only do this on request.

## Privacy

- The second look goes to the same model that has already read the passages for the answer. Vault values are blacked out.
- If a knowledge base was switched to “only local” after the answer, “Check closely” does not send its text to an API.
- The text of web pages is not stored. They can be checked right after the answer, not later.

Tests: `tests/test_belege.py`, `node e2e/belege.mjs` (screenshots 1324–1327).
