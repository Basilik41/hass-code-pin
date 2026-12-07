#!/bin/bash
# Tests unitaires et d'intégration (pytest-homeassistant-custom-component, Home Assistant 2026.2).
cd "$(dirname "$0")/.."
exec /home/claude/venv-jl/bin/python -m pytest -q -p no:cacheprovider "$@"
