# Paired architecture comparison

Execution used `offline-readback-fixture` in offline mode.

Dataset SHA-256 `46c01aea0857738495eb3f8393334a6c501d72012dfc1c7955fae0549fc27830`

Offline engineering checks use scripted responses, estimated prompt tokens and local latency. No provider cache measurement.

A grounded detection requires a verified P1/P2 citation on the expected path overlapping the labeled lines.
The normal bucket contains the original long-diff cases. Its label does not control the adaptive router.
Parallel counts reflect actual routing. The shared evidence budget is 2,400 tokens per review.

## overall

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 40 | 0.0833 | 0.5000 | 0.0455 | 0.0455 | 0.0556 | 4430.8750 | n/a | 1.0000 | 23.6750 | 0 |
| A2 fixed_multi_agent | 40 | 0.3704 | 1.0000 | 0.2273 | 0.0000 | 0.0000 | 47700.6750 | n/a | 9.4000 | 58.8250 | 40 |
| A3 single_loop_offload | 40 | 0.3704 | 1.0000 | 0.2273 | 0.0000 | 0.0000 | 23719.3250 | n/a | 3.5000 | 41.9000 | 0 |
| A4 adaptive_hybrid | 40 | 0.3704 | 1.0000 | 0.2273 | 0.0000 | 0.0000 | 27185.8750 | n/a | 4.6250 | 42.4750 | 8 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 1.0 (0 improved, 0 regressed)

## normal_pr

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 32 | 0.1053 | 0.5000 | 0.0588 | 0.0588 | 0.0667 | 4726.1250 | n/a | 1.0000 | 25.0938 | 0 |
| A2 fixed_multi_agent | 32 | 0.4545 | 1.0000 | 0.2941 | 0.0000 | 0.0000 | 53344.4688 | n/a | 10.0000 | 66.7500 | 32 |
| A3 single_loop_offload | 32 | 0.4545 | 1.0000 | 0.2941 | 0.0000 | 0.0000 | 27669.2500 | n/a | 3.8750 | 48.1562 | 0 |
| A4 adaptive_hybrid | 32 | 0.4545 | 1.0000 | 0.2941 | 0.0000 | 0.0000 | 28552.2812 | n/a | 4.0312 | 47.1250 | 0 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 0.0625 (5 improved, 0 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 1.0 (0 improved, 0 regressed)

## large_pr

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 8 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 3249.8750 | n/a | 1.0000 | 18.0000 | 0 |
| A2 fixed_multi_agent | 8 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 25125.5000 | n/a | 7.0000 | 27.1250 | 8 |
| A3 single_loop_offload | 8 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 7919.6250 | n/a | 2.0000 | 16.8750 | 0 |
| A4 adaptive_hybrid | 8 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 21720.2500 | n/a | 7.0000 | 23.8750 | 8 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 1.0 (0 improved, 0 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 1.0 (0 improved, 0 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 1.0 (0 improved, 0 regressed)

