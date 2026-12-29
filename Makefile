.PHONY: install lint test run streamlit check docker-build docker-run

install:
	python -m venv .venv && .venv/bin/pip install -e ".[dev,prod]"

lint:
	ruff check src tests

test:
	pytest

run:
	uvicorn ai_compliance_agent.server:app --port 8000

streamlit:
	streamlit run src/ai_compliance_agent/streamlit_app.py

check:
	python scripts/check_setup.py

docker-build:
	docker build -t ai-compliance-agent:2.0.0 .

docker-run:
	docker compose up --build
