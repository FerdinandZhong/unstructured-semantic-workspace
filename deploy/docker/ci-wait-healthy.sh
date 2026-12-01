#!/bin/sh
# Waits until the container named $1 is healthy. Fails when it exits or after 5 minutes.
name="$1"
i=0
while [ "$i" -lt 60 ]; do
  state=$(docker inspect -f '{{.State.Health.Status}} {{.State.Status}}' "$name")
  case "$state" in
    healthy*) echo "healthy"; exit 0 ;;
    *exited*) echo "container exited"; docker logs "$name" 2>&1 | tail -40; exit 1 ;;
  esac
  i=$((i + 1))
  sleep 5
done
echo "not healthy after 5 minutes: $state"
exit 1
