#!/usr/bin/env bash
# Fail if the repository (tracked files or any commit's changes) contains
# personal or secret data. Run before publishing or pushing.
#
# Extra strings to block (real calendar IDs, domains, device address, ...)
# go one per line in .publish-denylist, which is git-ignored.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

fail=0
report() { echo "FAIL: $1"; fail=1; }

content() {
  git grep -I -h -e '' -- . 2>/dev/null || true
  git log -p --all --format= 2>/dev/null | sed -E "s/^[+ -]//" || true
}

all_text="$(content)"

emails="$(grep -oE '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' <<<"$all_text" \
  | grep -viE '@example\.(com|org|net)$' | sort -u || true)"
[ -n "$emails" ] && report "email addresses found:"$'\n'"$emails"

macs="$(grep -oE '\b([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b' <<<"$all_text" \
  | grep -viE '^AA:BB:CC:DD:EE:FF$' | sort -u || true)"
[ -n "$macs" ] && report "MAC addresses found:"$'\n'"$macs"

if [ -f .publish-denylist ]; then
  while IFS= read -r needle; do
    [ -z "$needle" ] && continue
    case "$needle" in \#*) continue ;; esac
    if grep -qiF -- "$needle" <<<"$all_text"; then
      report "denylisted string found (line from .publish-denylist)"
    fi
  done < .publish-denylist
else
  echo "note: no .publish-denylist file; only generic checks ran"
fi

tracked="$(git ls-files --full-name | grep -E '(^|/)\.env$|token.*\.json$|client_secret.*\.json$' || true)"
[ -n "$tracked" ] && report "secret-looking files are tracked:"$'\n'"$tracked"

authors="$(git log --all --format='%ae%n%ce' | sort -u)"
echo "commit author/committer emails (published with the history):"
echo "$authors" | sed 's/^/  /'

if [ "$fail" -eq 0 ]; then echo "OK: nothing personal or secret found"; fi
exit "$fail"
