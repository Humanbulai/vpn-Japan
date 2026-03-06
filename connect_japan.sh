#!/bin/bash
cd "$(dirname "$0")"
if [ "$EUID" -ne 0 ]; then
    echo "Requesting admin privileges..."
    sudo python3 vpn.py connect
else
    python3 vpn.py connect
fi
