IMAGE ?= yubi-bond-pricer

.PHONY: run build test demo local-install

## One command: build the image and run tests + sample pricing + adversarial run + benchmark
run: build
	docker run --rm $(IMAGE)

build:
	docker build -t $(IMAGE) .

## Without Docker (Python 3.11)
local-install:
	python -m pip install -r requirements.lock

test:
	PYTHONPATH=src python -m pytest

demo:
	PYTHONPATH=src python -m bondpricer demo --out out