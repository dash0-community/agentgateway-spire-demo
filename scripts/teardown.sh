#!/usr/bin/env bash
# Deletes the guide's kind cluster.
set -euo pipefail
kind delete cluster --name cc-mcpguard
