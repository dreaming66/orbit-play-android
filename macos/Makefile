PYTHON ?= python3
HELPER ?= ../app/src/main/assets/orbit-play.elf
.DEFAULT_GOAL := help
.PHONY: help setup run desktop test package installer
help:
	@echo 'make setup | run | desktop | test | package | installer (HELPER=/path/to/orbit-play.elf)'
setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install -r requirements.txt
	.venv/bin/python tools/setup-controller.py
	.venv/bin/python tools/setup-engine.py
run:
	.venv/bin/python -m orbit_play
desktop:
	.venv/bin/python -m orbit_play --desktop
test:
	$(PYTHON) -m unittest discover -s tests -v
package:
	.venv/bin/python tools/package.py --helper "$(HELPER)"
installer:
	.venv/bin/python tools/package.py --helper "$(HELPER)" --installer
