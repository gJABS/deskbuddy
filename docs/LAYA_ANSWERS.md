# Regenerating Laya's precomputed answers

Back to the [README](../README.md).

## Why the answers are precomputed

Laya never sees video or numbers. It only sees template sentences, and there are just 32 of them: 24 about
posture (4 head levels × 3 lean levels × 2 tilt states) and 8 about the phone (2 gaze states × 4 phone
placements). Laya gave the same answer to each sentence every time, so its answers ship with the app in
[`desk_buddy/laya_answers.json`](../desk_buddy/laya_answers.json).

The stored answers let Desk Buddy run without Ollama, which matters on hosts without a GPU: Laya's own
benchmark is about 580 ms per question on 4 CPU cores, and each judgment asks two questions. When Ollama
isn't reachable, the page header shows **Laya (precomputed)**.

The file records a **fingerprint** of the two questions, plus the model name, model digest, and Ollama
version used to build it.

## When to rebuild

Rebuild after you change any of these:

- a sentence template in [`posture.py`](../desk_buddy/posture.py)
- the posture or phone question in [`judge.py`](../desk_buddy/judge.py)
- the Laya model or its version

Until you rebuild, the tests fail, so stale answers can't pass CI. If a stale file reaches a running app
anyway, the app ignores it, uses a simple threshold rule instead, and the header shows
**Laya unavailable · using rule**.

## Steps

1. Start Ollama (open the app, or run `ollama serve` in another terminal) and download the model:

   ```sh
   ollama pull laya
   ```

2. From the `desk-buddy` folder, with your Python environment active, run:

   ```sh
   python -m desk_buddy.build_answers
   ```

   This asks Laya about all 32 sentences **twice**. If any answer changes between the two runs, it writes
   nothing and names the sentence whose answer changed. Otherwise it overwrites `desk_buddy/laya_answers.json`.

3. Check the result against live Laya and the rest of the code:

   ```sh
   pytest tests/test_answers.py tests/test_judge_live.py
   ```

   `test_judge_live.py` needs Ollama running and skips itself otherwise.

4. Commit the new `laya_answers.json` together with the change that required it.

## Changing the sentences or questions

Laya works best when:

- measurements are described in **words, not numbers**. Given "head height 70% of calibrated", it scored
  about 0.6 for every head drop from 0% to 40%.
- posture is asked as a **choice** question (upright, slouching, leaning in, tilted), not yes/no.
- questions refer to **"the state text"**. Direct questions scored about 0 for everything.

If you add a sentence variant, the number of stored sentences grows with it. Keep that number small so every
possible sentence can be precomputed.
