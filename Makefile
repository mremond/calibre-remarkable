CALIBRE_PATH := /Applications/calibre.app/Contents/MacOS
PLUGIN_NAME := remarkable_sync
VERSION := $(shell python3 scripts/plugin_version.py)
ZIP := $(PLUGIN_NAME)-$(VERSION).zip

.PHONY: install run dev clean build dist bump

install: build
	$(CALIBRE_PATH)/calibre-customize -a $(ZIP)

run:
	$(CALIBRE_PATH)/calibre-debug -g

dev: install run

build:
	python3 scripts/build_zip.py

dist: clean build

# VERSION is the current version by default; bump needs it on the command line.
bump:
	@test "$(origin VERSION)" = "command line" || { echo "usage: make bump VERSION=x.y.z"; exit 1; }
	python3 scripts/bump_version.py $(VERSION)

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
	rm -f $(PLUGIN_NAME)-*.zip 2>/dev/null || true
