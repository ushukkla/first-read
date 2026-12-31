PY := .venv/bin/python

.PHONY: setup run test eval eval-live record mutation frontend data reset

setup:            ## create a virtual environment and install everything needed to run and test
	python3 -m venv .venv
	$(PY) -m pip install -q --upgrade pip
	$(PY) -m pip install -q -r requirements-dev.txt

run:              ## start First Read on http://127.0.0.1:8000
	$(PY) run.py

test:             ## unit, workflow and API tests, no model needed
	$(PY) -m pytest -q

eval:             ## score the rules-only control group, no model needed
	$(PY) -m evals.run --mode rules

eval-live:        ## score the live agents (needs ANTHROPIC_API_KEY)
	$(PY) -m evals.run --mode live --resume

record:           ## run the demo set live and save it for replay (needs ANTHROPIC_API_KEY)
	$(PY) -m evals.run --mode live --set demo --record

mutation:         ## break each safeguard on purpose and check that a test fails
	$(PY) tests/mutation_check.py

frontend:         ## rebuild the front end (needs Node 20 or later)
	cd frontend && npm ci && npm run build

data:             ## regenerate the synthetic guide and emails (needs LibreOffice)
	$(PY) -m data.generate

reset:            ## delete local demo data
	rm -rf var
