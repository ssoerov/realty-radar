.PHONY: demo test run

demo:
	PYTHONPATH=src python3 -m realty_radar run --config config.example.toml --once

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

run:
	PYTHONPATH=src python3 -m realty_radar run --config config.toml

