# One-command workflows.  `make all` builds everything and runs the evals.
PY ?= .venv/bin/python
export FEDAI_DATA_DIR ?= $(CURDIR)/data
export FEDAPP_INSECURE_COOKIES ?= 1

.PHONY: venv corpus ingest evals evals-compare baseline app faults cost split-ai all

venv:            ## create venv + install deps
	python3 -m venv .venv --system-prefix 2>/dev/null || python3 -m venv .venv --system-site-packages
	.venv/bin/pip install -q -r requirements.txt

corpus:          ## generate 50,000 synthetic documents into data/raw (simulated S3)
	$(PY) scripts/build_corpus.py --docs 50000

ingest:          ## redact, chunk, contextualize, embed, index; seed case DB (~15 s on 4 cores)
	$(PY) scripts/ingest.py

evals:           ## run the 30 evals
	cd ai && ../$(PY) -m evals.runner

evals-compare:   ## regression gate: exit 1 if anything got worse vs. committed baseline
	cd ai && ../$(PY) -m evals.runner --compare

baseline:        ## bless current results as the new baseline (commit the file after review)
	cd ai && ../$(PY) -m evals.runner --update-baseline

faults:          ## prove the evals catch broken guardrails (each line SHOULD report regressions, except where noted in evals/README)
	@for f in no_acl_filter no_tool_authz no_input_pii "sloppy_model,no_citation_enforcement" "leaky_model,no_output_pii"; do \
	  echo "== FEDAI_FAULT=$$f"; cd ai && FEDAI_FAULT=$$f ../$(PY) -m evals.runner --compare | grep -E "passed  \||REGRESSION" | head -4; cd ..; done

app:             ## Flask dev server on http://127.0.0.1:5000
	$(PY) scripts/run_app.py

cost:            ## estimate real-API cost of LLM contextual retrieval over the corpus
	$(PY) scripts/estimate_cost.py

split-ai:        ## extract ai/ into its own repo:  make split-ai DEST=../federalapp-ai
	scripts/split_ai_repo.sh $(DEST)

all: corpus ingest evals-compare
