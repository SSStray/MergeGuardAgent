# Paired architecture comparison

Execution used `gpt-6-luna` in live mode.

Dataset SHA-256 `46c01aea0857738495eb3f8393334a6c501d72012dfc1c7955fae0549fc27830`

Live provider measurements. Calls count logical completions including independent reviews and repairs.

A grounded detection requires a verified P1/P2 citation on the expected path overlapping the labeled lines.
The normal bucket contains the original long-diff cases. Its label does not control the adaptive router.
Parallel counts reflect actual routing. The shared evidence budget is 2,400 tokens per review.

## overall

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 40 | 0.4667 | 0.8750 | 0.3182 | 0.2273 | 0.0556 | 4096.3000 | 0.0000 | 1.0000 | 9628.9250 | 0 |
| A2 fixed_multi_agent | 40 | 0.6667 | 1.0000 | 0.5000 | 0.5000 | 0.0000 | 36568.9750 | 0.3993 | 8.2500 | 60312.5500 | 40 |
| A3 single_loop_offload | 40 | 0.8108 | 1.0000 | 0.6818 | 0.6364 | 0.0000 | 14614.4750 | 0.5278 | 2.6250 | 20888.7750 | 0 |
| A4 adaptive_hybrid | 40 | 0.6667 | 1.0000 | 0.5000 | 0.5000 | 0.0000 | 20896.8250 | 0.2242 | 4.3250 | 37359.7750 | 8 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 0.125 (6 improved, 1 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 0.01171875 (10 improved, 1 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 0.266845703125 (9 improved, 4 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 0.125 (4 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 1.0 (5 improved, 5 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 0.2890625 (2 improved, 6 regressed)

## normal_pr

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 32 | 0.2000 | 0.6667 | 0.1176 | 0.0000 | 0.0667 | 4395.1250 | 0.0000 | 1.0000 | 9190.1875 | 0 |
| A2 fixed_multi_agent | 32 | 0.5217 | 1.0000 | 0.3529 | 0.3529 | 0.0000 | 38014.8750 | 0.3933 | 8.1250 | 59624.0000 | 32 |
| A3 single_loop_offload | 32 | 0.7407 | 1.0000 | 0.5882 | 0.5294 | 0.0000 | 14868.8125 | 0.5570 | 2.4062 | 19388.9375 | 0 |
| A4 adaptive_hybrid | 32 | 0.6923 | 1.0000 | 0.5294 | 0.5294 | 0.0000 | 20632.9688 | 0.2118 | 3.4375 | 34894.2188 | 0 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 0.125 (6 improved, 1 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 0.01171875 (10 improved, 1 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 0.021484375 (9 improved, 1 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 0.125 (4 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 0.453125 (5 improved, 2 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 1.0 (2 improved, 3 regressed)

## large_pr

| Mode | N | F1 | Precision | Recall | Grounded line recall | FPR | Mean prompt | Cache hit | Calls | ms | Parallel |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| A1 single_call_trunc | 8 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 2901.0000 | 0.0000 | 1.0000 | 11383.8750 | 0 |
| A2 fixed_multi_agent | 8 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 30785.3750 | 0.4286 | 8.7500 | 63066.7500 | 8 |
| A3 single_loop_offload | 8 | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.0000 | 13597.1250 | 0.4001 | 3.5000 | 26888.1250 | 0 |
| A4 adaptive_hybrid | 8 | 0.5714 | 1.0000 | 0.4000 | 0.4000 | 0.0000 | 21952.2500 | 0.2708 | 7.8750 | 47222.0000 | 8 |

Two-sided exact McNemar tests on paired classification correctness

- A2 fixed_multi_agent vs A1 single_call_trunc p = 1.0 (0 improved, 0 regressed)
- A3 single_loop_offload vs A1 single_call_trunc p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A1 single_call_trunc p = 0.25 (0 improved, 3 regressed)
- A3 single_loop_offload vs A2 fixed_multi_agent p = 1.0 (0 improved, 0 regressed)
- A4 adaptive_hybrid vs A2 fixed_multi_agent p = 0.25 (0 improved, 3 regressed)
- A4 adaptive_hybrid vs A3 single_loop_offload p = 0.25 (0 improved, 3 regressed)

