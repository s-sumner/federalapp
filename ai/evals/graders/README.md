# `graders/`
`code.py` registers deterministic graders in `GRADERS` (`fn(spec, run) -> (passed, detail)`); `judge.py` builds judge requests, parses JSON scores and batches calls. `runner.py` looks graders up by `spec["type"]`; a *crashing* grader counts as a failure, never a pass. Add a grader = decorate a function in `code.py`, reference it from `cases.json`.
