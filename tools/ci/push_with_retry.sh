#!/bin/bash
# tools/ci/push_with_retry.sh
# Concurrency-safe push to main (fetch + rebase + retry; NEVER git push --force).
set -e

MAX_RETRIES="${1:-5}"
SLEEP_SEC="${2:-5}"

echo "[push_with_retry] starting (max=$MAX_RETRIES, sleep=$SLEEP_SEC)"
for i in $(seq 1 "$MAX_RETRIES"); do
    echo "[push_with_retry] attempt $i"
    git fetch origin main || true
    if git rebase origin/main; then
        if git push origin HEAD:main; then
            echo "[push_with_retry] push ok (attempt $i)"
            exit 0
        fi
    else
        echo "[push_with_retry] rebase conflict on attempt $i, aborting..."
        git rebase --abort 2>/dev/null || true
    fi
    sleep "$SLEEP_SEC"
done

echo "::error::[push_with_retry] failed after $MAX_RETRIES retries"
exit 1
