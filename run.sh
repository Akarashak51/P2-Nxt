#!/usr/bin/env bash
# Start the web interface. Pass --demo to use the fictional laptop.
cd "$(dirname "$0")" && exec python3 -m hwqa web "$@"
