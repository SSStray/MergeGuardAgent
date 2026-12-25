# MergeGuardAgent SWRBench evaluation (live, 100 PRs)

Live evaluation. Functional annotations are reference defects. Clean labels reflect the supplied dataset.

Review model `gpt-6-luna` · Judge `gpt-6.2-sol` · Seed 20261223

Source ZZR0/SWRench (SWRBench, arXiv:2509.01494). SHA-256 `7048e7a92ea9f7a1e6812646694a040582448cc1dd9d515264a4b55071aff95d`

Sample SHA-256 `1492465deda31deff0fcb333b7cae83c5022f546b510506b2f66729c6f3acfbb`

All 50 positive PRs checked. 87 known resolution SHA entries, 12 annotations without a supplied fix and zero overlaps with pre-review commits.

## Review protocol

- B1 receives one complete numbered diff in one primary call. 0 truncated PRs. Maximum numbered evidence 35,681 tokens within 36,000.
- B2 reviews whole files in up to five parallel groups. The lead sees the original diff and all file reports.
- MPA runs three parallel orthogonal perspectives (correctness/edge-cases, API/contract/security, intent/regression) sharing one static system prefix, followed by a verification aggregator over the complete numbered diff.
- M1 can read up to 4,000 tokens over 4 turns.
- M2 replays the exact M1 primary turns and adds an independent review for blockers or confidence below 0.75.
- All arms use the same skill, neutral review policy, citation checks and localized repair.
- The run rotates all six orders of B1, B2 and the adjacent M1/M2 pair across a seeded PR ranking.

## Sample

Raw cl100k_base counts include one newline between file patches. Short is below 1,500, medium is 1,500 through 3,999 and long is 4,000 through 32,000.

| Bucket | Positive | Clean | Min | Median | Max |
|---|---:|---:|---:|---:|---:|
| short | 17 | 17 | 76 | 392 | 957 |
| medium | 16 | 16 | 1549 | 2265 | 3762 |
| long | 17 | 17 | 4131 | 7166.5 | 29073 |

astropy/astropy (13), django/django (2), matplotlib/matplotlib (14), mwaskom/seaborn (4), pallets/flask (3), psf/requests (5), pydata/xarray (10), pylint-dev/pylint (7), pytest-dev/pytest (5), scikit-learn/scikit-learn (15), sphinx-doc/sphinx (7), sympy/sympy (15)

## Scoring

A positive prediction is a blocking recommendation, blocking issue or blocking finding. A defect match additionally requires a P1/P2 finding identifying a reference defect. A mismatched positive counts as a false alarm and a miss. Clean PRs are correct in both tests only when passed.

Grounding is the fraction of final P1/P2 findings passing source, bounds and read coverage checks. Cache rate is total hit tokens divided by total prompt tokens. A dash indicates unavailable data. Means include repair and review calls and exclude judging. Paired M2 includes replayed usage and elapsed model time.

After reuse of identical inputs, scoring required 16 separate judge calls. The run replayed 0 primary or unchanged repair calls.

McNemar tests are two-sided exact paired tests without multiplicity adjustment. Each pair lists discordances in left-only correct / right-only correct order.

## Overall (100 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.4103 | 0.5714 | 0.3200 | 0.2400 | 0.1026 | 0.1429 | 0.0800 | 0.9189 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 8768.6 | – | 1.04 | 12286.5 | 0 | 4 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|

## Short (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.1905 | 0.5000 | 0.1176 | 0.1176 | 0.0952 | 0.2500 | 0.0588 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 4062.9 | – | 1.00 | 10725.8 | 0 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|

## Medium (32 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.3704 | 0.4545 | 0.3125 | 0.3750 | 0.0000 | 0.0000 | 0.0000 | 0.8571 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 6548.0 | – | 1.03 | 12889.9 | 0 | 1 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|

## Long (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.6000 | 0.6923 | 0.5294 | 0.2353 | 0.2000 | 0.2308 | 0.1765 | 0.9474 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 15564.4 | – | 1.09 | 13279.1 | 0 | 3 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
