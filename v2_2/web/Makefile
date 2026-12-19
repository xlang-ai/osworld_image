PYTHON ?= python3
.PHONY: init test check aws-web verify-web generic-web
init:
	packer init packer
test:
	$(PYTHON) -m unittest discover -v -s tests
check: test
	$(PYTHON) build.py --check
aws-web:
	$(PYTHON) build.py
verify-web:
	$(PYTHON) build.py --verify-only
generic-web:
	$(PYTHON) generic_build.py --host "$(WEB_HOST)" --key "$(WEB_OPERATOR_PRIVATE_KEY)"
