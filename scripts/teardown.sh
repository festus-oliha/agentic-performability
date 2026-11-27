#!/usr/bin/env bash
# Deletes the kind cluster (all data in it are lost; results/ on your disk are kept).
set -euo pipefail
kind delete cluster --name apm
