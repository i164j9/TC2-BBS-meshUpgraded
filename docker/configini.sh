#!/bin/sh
set -eu

config_dir=/home/mesh/bbs/config
defaults_dir=/home/mesh/bbs/defaults

if [ ! -f "$config_dir/config.ini" ]; then
    cp "$defaults_dir/example_config.ini" "$config_dir/config.ini"
fi

if [ ! -f "$config_dir/fortunes.txt" ]; then
    cp "$defaults_dir/fortunes.txt" "$config_dir/fortunes.txt"
fi

set -- python3 /home/mesh/bbs/server.py --config "$config_dir/config.ini"

interface_type=${BBS_INTERFACE_TYPE:-${MESHTASTIC_INTERFACE_TYPE:-}}
serial_port=${BBS_SERIAL_PORT:-${MESHTASTIC_SERIAL_PORT:-}}

if [ -n "$interface_type" ]; then
    set -- "$@" --interface-type "$interface_type"
fi

if [ -n "$serial_port" ]; then
    set -- "$@" --port "$serial_port"
fi

if [ -n "${MESHTASTIC_TCP_HOST:-}" ]; then
    set -- "$@" --host "$MESHTASTIC_TCP_HOST"
fi

exec "$@"
