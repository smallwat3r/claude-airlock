# Shortcuts for working on the sandbox itself, and the checks CI runs
# (.github/workflows/ci.yml calls these targets). What ruff, mypy and
# pytest check, and by which rules, is in pyproject.toml.

# The tools and the Python they run on are uv's, at the versions of uv.lock
UV_RUN ?= uv run --locked
# Inside a sandbox the project's .venv is the host's, made for a Python the
# sandbox may not have, and uv would make it again for the sandbox's and
# break it for the host. The sandbox's own environment is kept in its
# cache instead, which outlives the session unless CLAUDE_AIRLOCK_CACHE=0
ifdef CLAUDE_AIRLOCK_SANDBOX
export UV_PROJECT_ENVIRONMENT ?= $(HOME)/.cache/claude-airlock-venv
endif
PYTHON ?= $(UV_RUN) python
RUFF ?= $(UV_RUN) ruff
MYPY ?= $(UV_RUN) mypy
# The tests need their own group alone, as CI installs it
PYTEST ?= $(UV_RUN) --no-default-groups --group test pytest
COVERAGE ?= $(UV_RUN) --no-default-groups --group test --group coverage coverage
SHELLCHECK ?= shellcheck

LAUNCHER := bin/claude-airlock
SHELL_SOURCES := docker/squid-ask-helper.sh \
	test/smoke/run.sh \
	$(wildcard test/smoke/inside/*.sh)
# What runs in the image, on its Debian Python 3.11 (ruff's per-file
# targets in pyproject.toml hold their syntax to it, mypy what they call)
IMAGE_PYTHON := claude_airlock/recording/procwatch \
	docker/features/excalidraw/excalidraw-export

.DEFAULT_GOAL := help

.PHONY: help
help: ## List the targets
	@awk 'BEGIN { FS = ":.*## " } /^[a-z-]+:.*## / \
		{ printf "  %-12s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

.PHONY: check
check: lint types test bare ## Everything CI checks but the image build

.PHONY: lint
lint: ## ruff, its formatter and shellcheck
	$(RUFF) check
	$(RUFF) format --check
	$(SHELLCHECK) $(SHELL_SOURCES)

.PHONY: types
types: ## mypy, and at the image's Python 3.11 what runs on it
	$(MYPY)
	$(MYPY) --python-version 3.11 $(IMAGE_PYTHON)

.PHONY: test
test: ## The unit tests, the Dockerfile of every feature among them, without Docker. One topic: make test K=trace
	$(PYTEST) $(if $(K),-k '$(subst ','\'',$(K))')

# The report is made whether the tests pass or not, and the target ends
# with their status. What is measured and how it is reported is in
# pyproject.toml, no figure is required of it.
.PHONY: coverage
coverage: ## The unit tests measured, the launchers they start included: what they leave unrun, least covered first, and htmlcov/index.html
	$(COVERAGE) erase
	$(COVERAGE) run -m pytest $(if $(K),-k '$(subst ','\'',$(K))'); \
	status=$$?; \
	$(COVERAGE) combine --quiet && \
	$(COVERAGE) report && \
	$(COVERAGE) html --quiet && \
	exit $$status

.PHONY: bare
bare: ## The launcher on the standard library alone, as it runs for its users
	$(UV_RUN) --no-default-groups python $(LAUNCHER) --dockerfile | grep -q '^ENTRYPOINT'

.PHONY: smoke
smoke: ## The end-to-end test, on the host against a real Docker daemon
	test/smoke/run.sh

.PHONY: rebuild
rebuild: ## Rebuild the image from scratch, without the layer cache
	$(LAUNCHER) --rebuild

.PHONY: prune
prune: ## Delete all sandbox images but the current one
	$(LAUNCHER) --prune

.PHONY: dockerfile
dockerfile: ## Print the generated Dockerfile
	@$(LAUNCHER) --dockerfile

# A pin that moved as a pin is there to catch stops update-pins.py with
# nothing written. Once checked, it is taken by its name and new value as
# the run says them: make pins TAKE='NAME=VALUE ...'
.PHONY: pins
pins: ## Refresh every pinned version, checksum and image digest. One held back, once checked: make pins TAKE='NAME=VALUE ...'
	docker/update-pins.py $(foreach take,$(TAKE),--take '$(subst ','\'',$(take))')
	uv lock --upgrade

.PHONY: upgrade
upgrade: pins rebuild ## Refresh the pins, then rebuild the image
