.PHONY: demo doctor healthcheck status test run

demo:
	PYTHONPATH=src python3 -m realty_radar run --config config.example.toml --once

test:
	PYTHONPATH=src python3 -m unittest discover -s tests -v

run:
	PYTHONPATH=src python3 -m realty_radar run --config config.toml

doctor:
	PYTHONPATH=src python3 -m realty_radar doctor --config config.toml

status:
	PYTHONPATH=src python3 -m realty_radar status --config config.toml

healthcheck:
	PYTHONPATH=src python3 -m realty_radar healthcheck --config config.toml
