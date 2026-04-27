.PHONY: install lint test clean build publish-dev

install:
	pip install -e ".[dev]"

lint:
	ruff check swarms_solana_adapter/ tests/
	mypy swarms_solana_adapter/

fmt:
	ruff format swarms_solana_adapter/ tests/

test:
	pytest tests/ -v --tb=short

clean:
	rm -rf build/ dist/ *.egg-info .pytest_cache .mypy_cache

build: clean
	python -m build

publish-dev: build
	python -m twine upload --repository testpypi dist/*

publish: build
	python -m twine upload dist/*
