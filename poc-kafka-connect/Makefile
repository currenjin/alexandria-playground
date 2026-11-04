.PHONY: up register test verify status source sink events positions restart logs down reset

PYTHON ?= python3
export CONNECT_PORT ?= 18083

up:
	docker compose up -d --wait --wait-timeout 180

register:
	$(PYTHON) scripts/lab.py register

test:
	$(PYTHON) -m unittest discover -s tests -v

verify: up
	PIPELINE_TESTS=1 $(PYTHON) -m unittest discover -s tests -v

status:
	$(PYTHON) scripts/lab.py status

source:
	docker compose exec source-db psql -U postgres -d orders

sink:
	$(PYTHON) scripts/lab.py rows

events:
	$(PYTHON) scripts/lab.py events

positions:
	$(PYTHON) scripts/lab.py positions

restart:
	docker compose restart connect

logs:
	docker compose logs --tail 100 --follow

down:
	docker compose down --remove-orphans

# Deletes only this Compose project's lab data. Not needed for ordinary restart.
reset:
	docker compose down --volumes --remove-orphans
