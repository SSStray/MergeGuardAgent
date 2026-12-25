# DevAgent SWRBench evaluation (offline, 100 PRs)

**Offline smoke test only.** Scripted reviewers, a no-match judge stub, estimated prompt tokens and local timings exercise the harness. These numbers cannot establish model quality or cost.

Review model `offline-readback-fixture` · Judge `offline-no-match-stub` · Seed 20261223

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

After reuse of identical inputs, scoring required 3 separate judge calls. The run replayed 407 primary or unchanged repair calls.

McNemar tests are two-sided exact paired tests without multiplicity adjustment. Each pair lists discordances in left-only correct / right-only correct order.

## Overall (100 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.0385 | 0.5000 | 0.0200 | 0.0200 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| B2 | 0.0385 | 0.5000 | 0.0200 | 0.0200 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M1 | 0.0392 | 1.0000 | 0.0200 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M2 | 0.0392 | 1.0000 | 0.0200 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 7577.0 | – | 1.00 | 13.1 | 0 | 0 |
| B2 | 20644.3 | – | 4.36 | 25.6 | 0 | 0 |
| M1 | 26441.5 | – | 4.07 | 57.4 | 0 | 0 |
| M2 | 26534.5 | – | 4.08 | 57.4 | 1 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M1 | 0 / 1 | 1 | 0 / 1 | 1 |
| B1_vs_M2 | 0 / 1 | 1 | 0 / 1 | 1 |
| B2_vs_M1 | 0 / 1 | 1 | 0 / 1 | 1 |
| B2_vs_M2 | 0 / 1 | 1 | 0 / 1 | 1 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |

## Short (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| B2 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| M1 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| M2 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 2843.1 | – | 1.00 | 8.2 | 0 | 0 |
| B2 | 8106.3 | – | 3.06 | 16.5 | 0 | 0 |
| M1 | 11159.4 | – | 2.94 | 25.7 | 0 | 0 |
| M2 | 11159.4 | – | 2.94 | 25.7 | 0 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M1 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B2_vs_M1 | 0 / 0 | 1 | 0 / 0 | 1 |
| B2_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |

## Medium (32 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| B2 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| M1 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |
| M2 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | – |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 5464.0 | – | 1.00 | 10.5 | 0 | 0 |
| B2 | 17294.6 | – | 4.84 | 22.8 | 0 | 0 |
| M1 | 27682.3 | – | 4.56 | 74.5 | 0 | 0 |
| M2 | 27682.3 | – | 4.56 | 74.5 | 0 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M1 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B2_vs_M1 | 0 / 0 | 1 | 0 / 0 | 1 |
| B2_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |

## Long (34 PRs)

| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B1 | 0.1053 | 0.5000 | 0.0588 | 0.0588 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| B2 | 0.1053 | 0.5000 | 0.0588 | 0.0588 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M1 | 0.1111 | 1.0000 | 0.0588 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |
| M2 | 0.1111 | 1.0000 | 0.0588 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 1.0000 |

| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 14299.5 | – | 1.00 | 20.4 | 0 | 0 |
| B2 | 36335.1 | – | 5.21 | 37.2 | 0 | 0 |
| M1 | 40555.9 | – | 4.74 | 72.9 | 0 | 0 |
| M2 | 40829.2 | – | 4.76 | 72.9 | 1 | 0 |

| Pair | PR discordances | PR p | Defect discordances | Defect p |
|---|---:|---:|---:|---:|
| B1_vs_B2 | 0 / 0 | 1 | 0 / 0 | 1 |
| B1_vs_M1 | 0 / 1 | 1 | 0 / 1 | 1 |
| B1_vs_M2 | 0 / 1 | 1 | 0 / 1 | 1 |
| B2_vs_M1 | 0 / 1 | 1 | 0 / 1 | 1 |
| B2_vs_M2 | 0 / 1 | 1 | 0 / 1 | 1 |
| M1_vs_M2 | 0 / 0 | 1 | 0 / 0 | 1 |
