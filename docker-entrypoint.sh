#!/bin/sh
# A mounted disk usually belongs to root. Hand the data folder to the app user, then drop root before the server starts.
set -e
if [ "$(id -u)" = 0 ]; then
  chown app:app /app/var
  export HOME=/home/app
  exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
