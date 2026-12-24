# Plot comparison: llama3:8b-instruct-q5_K_M vs Gemini Decision (gemini-decision-2)

Date: 2026-12-24. Source samples: 367 eligible `.plot.txt` reports; deterministic random sample (seed 42) of 60 films.
Positive = NFO plot of film A vs TXT plot of film A (30 cases).
Negative = NFO plot of film A vs TXT plot of a different film B (30 cases).

| Group | Model | Mean | Median | Min | Max |
|---|---|---:|---:|---:|---:|
| Same film (n=30) | llama3:8b-instruct-q5_K_M | 0.8533 | 0.8000 | 0.8000 | 1.0000 |
| Same film (n=30) | gemini-decision-2 | 0.9410 | 0.9624 | 0.7492 | 0.9843 |
| Different films (n=30) | llama3:8b-instruct-q5_K_M | 0.0300 | 0.0000 | 0.0000 | 0.9000 |
| Different films (n=30) | gemini-decision-2 | 0.0184 | 0.0158 | 0.0111 | 0.0374 |

| Threshold | Model | TP | FN | TN | FP | Accuracy |
|---:|---|---:|---:|---:|---:|---:|
| 0.70 | llama | 30 | 0 | 29 | 1 | 98.3% |
| 0.70 | decisions | 30 | 0 | 30 | 0 | 100.0% |
| 0.75 | llama | 30 | 0 | 29 | 1 | 98.3% |
| 0.75 | decisions | 29 | 1 | 30 | 0 | 98.3% |
| 0.80 | llama | 30 | 0 | 29 | 1 | 98.3% |
| 0.80 | decisions | 29 | 1 | 30 | 0 | 98.3% |
| 0.90 | llama | 11 | 19 | 29 | 1 | 66.7% |
| 0.90 | decisions | 26 | 4 | 30 | 0 | 93.3% |

Notes:
- Saved llama scores for positives are from the original reports; negative llama scores were rerun with the same llama3:8b-instruct-q5_K_M setup.
- Decisions scores come from the deployed Avior-tools instance (library v1.2.6, gemini-decision-2).
- Positive cases: 30; negative cases: 30; same film means NFO/TXT from same source sample.
