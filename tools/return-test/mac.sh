#!/bin/sh
set -eu
here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
wifi=$(/usr/sbin/networksetup -listallhardwareports | /usr/bin/awk '/Hardware Port: (Wi-Fi|AirPort)/ {getline; print $2; exit}')
if [ -n "$wifi" ]; then
  addr=$(/usr/sbin/ipconfig getifaddr "$wifi" || true)
  if [ -n "$addr" ]; then
    echo "Mac Wi-Fi IPv4: $addr"
    exec python3 -I "$here/run.py" mac --ip "$addr" "$@"
  fi
fi
exec python3 -I "$here/run.py" mac "$@"
