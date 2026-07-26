.PHONY: demo doctor healthcheck source-access status test train web worker run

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

source-access:
	PYTHONPATH=src python3 -m realty_radar source-access

web:
	PYTHONPATH=src python3 -m realty_radar web --config config.toml

worker:
	PYTHONPATH=src python3 -m realty_radar worker --config config.toml

train:
	PYTHONPATH=src python3 -m realty_radar train --config config.toml
