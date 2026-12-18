PYTHON ?= python3
.PHONY: init check
init:
	packer init packer
check: check-cpu-small check-cpu-large
check-%:
	$(PYTHON) build.py check $*
aws-%:
	$(PYTHON) build.py aws $*
verify-%:
	$(PYTHON) build.py verify $*
generic-%:
	$(PYTHON) build.py generic $*
.PHONY: matrix test
matrix:
	@$(PYTHON) matrix.py
test:
	$(PYTHON) -m unittest -v test_cpu
