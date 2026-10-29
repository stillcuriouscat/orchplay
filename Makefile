# The tests run in a Docker sandbox: non-root, no network, no capabilities, read-only, /tmp as tmpfs.
IMAGE ?= orchestrator-toolkit-tests

.PHONY: test
test:
	docker build -q -t $(IMAGE) tests
	docker run --rm --network none --cap-drop=ALL --security-opt=no-new-privileges:true --read-only \
	  --tmpfs /tmp:exec -e HOME=/tmp -v "$(CURDIR)":/src:ro -w /src $(IMAGE) \
	  python -m pytest -q -p no:cacheprovider tests
