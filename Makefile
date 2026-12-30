.PHONY: setup run test

setup: .venv/.installed .env

.venv/.installed: requirements.txt
	python3 -m venv .venv
	.venv/bin/pip install -r requirements.txt
	touch $@

.env:
	install -m 600 .env.example .env
	@echo "Created .env, add your JPJ_ID and JPJ_PASSWORD there"

# caffeinate keeps the Mac awake during a search
run: setup
	caffeinate -i .venv/bin/python app.py

test: .venv/.installed
	.venv/bin/playwright install chromium
	.venv/bin/python -u tests/test_app.py
