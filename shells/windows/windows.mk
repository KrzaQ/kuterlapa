# The Makefile's targets on Windows, where the root Makefile includes this
# file instead of its macOS part. Windows has none of the Unix tools the
# macOS recipes use (cp -R, ln -s, nc -U, osascript), so each target runs
# a task of shells/windows/kuterlapa.ps1. The recipes run in cmd, whatever
# sh is on the PATH.

SHELL := cmd.exe
.SHELLFLAGS := /c

.PHONY: help build test install run stop logs push hooks check-private clean
.DEFAULT_GOAL := help

# Where `make install` puts the app; the core goes in its core\ folder.
INSTALL_DIR ?= $(LOCALAPPDATA)\Programs\Kuterlapa
# The git remotes that `make push` pushes main to.
REMOTES ?= origin

TASK := powershell.exe -NoProfile -ExecutionPolicy Bypass -File shells\windows\kuterlapa.ps1

help: ## Show this help
	@$(TASK) help $(filter-out Makefile,$(MAKEFILE_LIST))

build: ## Build the core and the Windows app into build\windows
	$(TASK) build

test: ## Run the core's tests, build the app, and check that the Python code compiles
	$(TASK) test

install: ## Build, quit a running Kuterlapa, install the app, the CLI, the providers (speech, embed), the tools and example settings, and start it at login
	$(TASK) install -InstallDir "$(INSTALL_DIR)"

run: ## Start the installed app (the log is in ~\.local\state\kuterlapa\kuterlapa.log)
	$(TASK) run -InstallDir "$(INSTALL_DIR)"

stop: ## Quit the app and wait until it is gone, after a dictation that runs ends
	$(TASK) stop

logs: ## Follow the app log
	$(TASK) logs

push: ## Push main to every remote in REMOTES (default origin)
	$(TASK) push $(REMOTES)

hooks: ## Install the git pre-commit hook that blocks private text
	$(TASK) hooks

check-private: ## Check the staged changes for private text
	$(TASK) check-private

clean: ## Remove build output
	$(TASK) clean
