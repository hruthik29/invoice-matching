#!/bin/sh
set -e
if [ -z "$DATABASE_URL" ]; then
  # A throwaway database inside this container, for the demo. It is gone when the container is.
  bin=$(ls -d /usr/lib/postgresql/*/bin)
  "$bin/initdb" -D /tmp/db --auth=trust >/dev/null
  "$bin/pg_ctl" -D /tmp/db -w -o "-c listen_addresses='' -k /tmp -c shared_buffers=32MB" start >/dev/null
  export DATABASE_URL="postgresql:///postgres?host=/tmp"
fi
# The host's proxy passes on each visitor's address, which the limits on sign-in need.
exec uvicorn invoice_matching.app:main --factory --host 0.0.0.0 --port "$PORT" \
  --proxy-headers --forwarded-allow-ips="${TRUSTED_PROXY:-127.0.0.1}"
