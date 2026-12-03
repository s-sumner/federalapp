# `results/`
Each run writes `run-<UTC timestamp>.json` here (git-ignored): meta (backend, fingerprint, prompt/index version, faults), summary, per-case graders/judge/cost/tool trajectory/trace ids. Full traces are in the eval ops DB (`data/eval/ops.sqlite`, table `traces`).
