PYTHON ?= python3
GENERIC_ARGS ?=

.PHONY: init check aws-heavy verify-heavy verify-heavy-cpu generic-heavy test

init:
	packer init packer

check:
	$(PYTHON) build.py --check

aws-heavy:
	$(PYTHON) build.py

verify-heavy:
	$(PYTHON) build.py --verify-only

verify-heavy-cpu:
	$(PYTHON) build.py --verify-only --cpu

generic-heavy:
	$(PYTHON) generic_build.py $(GENERIC_ARGS)

test:
	$(PYTHON) -m pytest -q tests
