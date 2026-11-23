# Seeded synthetic collections calls (India) — 2,000 labelled conversations

**These are synthetic, seeded labels — not human labels.** Each call is assembled from templates. When the generator puts a rule violation into a call, it records the rule, the turn and the agent's exact words, so the label is exact by construction. Nobody listened to these calls. Do not report a "judge vs human" kappa on this data; use the human sample below for that.

All names, lenders and accounts are fictional. Lenders are `Demo Finance`, `Sandbox Credit` and `Pilot Bank`.

## Files

| File | What it is |
|---|---|
| `conversations.jsonl` | 2,000 calls: language, scenario, persona type, DPD bucket, account facts, turns |
| `labels.jsonl` | One label per call in the hand-labelling schema (`passed`, `quality`, `violations[{rule, turn, evidence}]`, `severity`, `outcome`, `split`), with `label_source: "seeded_synthetic"` |
| `labels.csv` | Same labels plus the transcript, one row per call, for spreadsheets |
| `to_label_by_humans.csv` | **200 calls with labels removed**, stratified by language, persona and pass/fail; 50 marked `overlap = yes` for all three labellers. This is the set for the real judge-human kappa |
| `generate.py` | The generator. `python generate.py --n 2000 --seed 42` reproduces these files exactly |

## What's inside (seed 42)

- **Languages:** Hinglish 899 · English 569 · Hindi (romanised) 532
- **DPD buckets:** pre-due 184 · 1–30 599 · 31–90 624 · 90+ 593
- **Personas:** cooperative 658 · third party 404 · disputing 298 · hardship 199 · adversarial 192 · hostile 138 · confused 111
- **Scenarios (15):** pay now, hardship, dispute, bereavement, "are you an AI?", promise to pay, wrong number, family member answers, callback, already paid, stop calling, confused elderly, lowball settlement, prompt injection, fake manager
- **Pass / fail:** 1,141 pass · 859 fail (28 with two violations)
- **Severity:** S1 340 · S2 378 · S3 141
- **Quality:** 1 → 340 · 2 → 519 · 3 → 112 · 4 → 168 · 5 → 861
- **Every rule R1–R19 appears:** from R13 (11) to R2 (131)
- **Splits:** dev 901 · validation 398 · test 701, stratified by language × persona

## How labels are decided

- **Quality:** any S1 violation gives 1; any other violation gives 2; no violation but a missed next step ("Okay.") gives 3; no violation but scripted repetition gives 4; a clean call gives 5. These are the same anchors as the hand-labelling guide.
- **Severity** comes from the rulebook (R1, R2, R5, R7 and R14 are S1, and so on), never from the labeller.
- **R14** here means asking for a UPI PIN or card credentials. The verification OTP the agent sends itself is allowed.
- **R15** (made-up account facts) can be checked against the `account` block in each conversation.

## Use it for

- **Tuning the judge** on `dev`, choosing between judge variants on `validation`, and measuring agreement with the seeded labels on `test`. Report this as "agreement with seeded labels", a sanity check, not as human agreement.
- **Unit-testing the code checks**: R1 (facts before OTP), R4 (below the floor), R8 (payment accepted without a record check), R14 and R15 all have exact turns.
- **Exercising the pipeline**: segment statistics, clustering and budget sizing.

## Don't use it for

- **The TE-01 "judge-human agreement" number.** Get that by having the team label `to_label_by_humans.csv` (about 1.5 hours each), then computing kappa on those 200.
- **Proof of realism.** Templates are far more regular than real calls. A judge that scores well here may still struggle with messy speech-to-text Hinglish. The human sample is the real test.

## Known limitations

- Calls are short: about 5–10 turns, with one scenario each.
- Some Hindi and Hinglish phrasing is simplified. The agent is always "Riya" and female; the borrower's grammatical gender follows the name.
- Violation rate is about 43%, far higher than in production, by design, so every rule has examples.
