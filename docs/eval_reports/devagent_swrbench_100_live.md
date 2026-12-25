# DevAgent SWRBench evaluation (live, 100 PRs)

Live evaluation. Functional annotations are reference defects. Clean labels reflect the supplied dataset.

Review model `gpt-6-luna` · Judge `gpt-6.2-sol` · Seed 20261223

Source ZZR0/SWRench (SWRBench, arXiv:2509.01494). SHA-256 `7048e7a92ea9f7a1e6812646694a040582448cc1dd9d515264a4b55071aff95d`

Sample SHA-256 `1492465deda31deff0fcb333b7cae83c5022f546b510506b2f66729c6f3acfbb`

All 50 positive PRs checked. 87 known resolution SHA entries, 12 annotations without a supplied fix and zero overlaps with pre-review commits.

## Review protocol

- B1 receives one complete numbered diff in one primary call. 0 truncated PRs. Maximum numbered evidence 35,681 tokens within 36,000.
- B2 reviews whole files in up to five parallel groups. The lead sees the original diff and all file reports.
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

After reuse of identical inputs, scoring required 38 separate judge calls. The run replayed 269 primary or unchanged repair calls.

McNemar tests are two-sided exact paired tests without multiplicity adjustment. Each pair lists discordances in left-only correct / right-only correct order.

## Overall (100 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.0615 | 0.1333 | 0.0400 | 0.8947 |
| B2 | 0.3429 | 0.6000 | 0.2400 | 0.1600 | 0.1143 | 0.2000 | 0.0800 | 0.8621 |
| M1 | 0.2712 | 0.8889 | 0.1600 | 0.0200 | 0.0339 | 0.1111 | 0.0200 | 0.9167 |
| M2 | 0.2456 | 1.0000 | 0.1400 | 0.0000 | 0.0351 | 0.1429 | 0.0200 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 7568.2 | – | 1.02 | 12279.6 | 0 | 2 |
| B2 | 21233.4 | – | 4.40 | 30642.7 | 0 | 4 |
| M1 | 15915.9 | – | 2.70 | 28022.5 | 0 | 1 |
| M2 | 18130.3 | – | 3.05 | 31950.2 | 36 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 8 / 5 | 0.58105469 | 7 / 5 | 0.77441406 |
| B1_vs_M1 | 5 / 5 | 1 | 2 / 4 | 0.6875 |
| B1_vs_M2 | 5 / 5 | 1 | 1 / 4 | 0.375 |
| B2_vs_M1 | 6 / 9 | 0.60723877 | 5 / 9 | 0.4239502 |
| B2_vs_M2 | 6 / 9 | 0.60723877 | 4 / 9 | 0.2668457 |
| M1_vs_M2 | 1 / 1 | 1 | 0 / 1 | 1 |

## Short (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.1111 | 1.0000 | 0.0588 | 0.0000 | 0.1111 | 1.0000 | 0.0588 | 1.0000 |
| B2 | 0.1000 | 0.3333 | 0.0588 | 0.1176 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M1 | 0.1111 | 1.0000 | 0.0588 | 0.0000 | 0.1111 | 1.0000 | 0.0588 | 1.0000 |
| M2 | 0.1111 | 1.0000 | 0.0588 | 0.0000 | 0.1111 | 1.0000 | 0.0588 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 2786.9 | – | 1.00 | 10103.6 | 0 | 0 |
| B2 | 8479.4 | – | 3.06 | 23055.5 | 0 | 0 |
| M1 | 10061.8 | – | 2.71 | 24594.5 | 0 | 0 |
| M2 | 10500.8 | – | 2.82 | 26139.8 | 4 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 2 / 0 | 0.5 | 3 / 0 | 0.25 |
| B1_vs_M1 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B2_vs_M1 | 0 / 2 | 0.5 | 0 / 3 | 0.25 |
| B2_vs_M2 | 0 / 2 | 0.5 | 0 / 3 | 0.25 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |

## Medium (32 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.3636 | 0.6667 | 0.2500 | 0.1250 | 0.0000 | 0.0000 | 0.0000 | 0.6667 |
| B2 | 0.2727 | 0.5000 | 0.1875 | 0.1875 | 0.0909 | 0.1667 | 0.0625 | 0.7778 |
| M1 | 0.3000 | 0.7500 | 0.1875 | 0.0625 | 0.0000 | 0.0000 | 0.0000 | 0.8000 |
| M2 | 0.2222 | 1.0000 | 0.1250 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 5727.3 | – | 1.06 | 14112.8 | 0 | 2 |
| B2 | 18432.2 | – | 4.91 | 34172.8 | 0 | 2 |
| M1 | 16698.1 | – | 2.75 | 31359.8 | 0 | 1 |
| M2 | 18519.6 | – | 3.03 | 34643.3 | 10 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 4 / 2 | 0.6875 | 2 / 2 | 1 |
| B1_vs_M1 | 3 / 3 | 1 | 1 / 2 | 1 |
| B1_vs_M2 | 3 / 3 | 1 | 0 / 2 | 0.5 |
| B2_vs_M1 | 2 / 4 | 0.6875 | 2 / 3 | 1 |
| B2_vs_M2 | 2 / 4 | 0.6875 | 1 / 3 | 0.625 |
| M1_vs_M2 | 1 / 1 | 1 | 0 / 1 | 1 |

## Long (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.4800 | 0.7500 | 0.3529 | 0.1176 | 0.0800 | 0.1250 | 0.0588 | 1.0000 |
| B2 | 0.5714 | 0.7273 | 0.4706 | 0.1765 | 0.2143 | 0.2727 | 0.1765 | 0.8824 |
| M1 | 0.3810 | 1.0000 | 0.2353 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M2 | 0.3810 | 1.0000 | 0.2353 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 14082.1 | 0.0480 | 1.00 | 12730.4 | 0 | 0 |
| B2 | 36623.9 | 0.0933 | 5.26 | 34907.4 | 0 | 2 |
| M1 | 21033.9 | 0.2255 | 2.65 | 28309.7 | 0 | 0 |
| M2 | 25393.5 | 0.2046 | 3.29 | 35225.9 | 22 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 2 / 3 | 1 | 2 / 3 | 1 |
| B1_vs_M1 | 2 / 2 | 1 | 1 / 2 | 1 |
| B1_vs_M2 | 2 / 2 | 1 | 1 / 2 | 1 |
| B2_vs_M1 | 4 / 3 | 1 | 3 / 3 | 1 |
| B2_vs_M2 | 4 / 3 | 1 | 3 / 3 | 1 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
