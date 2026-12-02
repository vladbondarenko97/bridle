#!/bin/sh
# Refuse commits that carry personal data. Terms from $BRIDLE_DENYLIST (default ~/.config/bridle/denylist.txt, one per line,
# kept OUTSIDE the repo) plus generic patterns: emails, phone numbers, tailnet IPs. Secrets: gitleaks.
# Install: ln -s ../../scripts/leakcheck.sh .git/hooks/pre-commit
list="${BRIDLE_DENYLIST:-$HOME/.config/bridle/denylist.txt}"
files=$(git diff --cached --name-only --diff-filter=ACM)
[ -z "$files" ] && exit 0
bad=0
if [ -f "$list" ] && git diff --cached -U0 | grep '^+' | grep -v '^+++' | grep -iqwFf "$list"; then
  echo "leakcheck: a denylisted term is in the staged changes (grep -iwFf \"$list\" to find it)"; bad=1
fi
if git diff --cached -U0 | grep '^+' | grep -v '^+++' \
   | grep -E '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}|\(?\b[2-9][0-9]{2}\)?[-. ][0-9]{3}[-. ][0-9]{4}\b|\b100\.(6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7])\.[0-9]+\.[0-9]+\b' \
   | grep -vE 'example\.(com|org)|noreply@|555[-. ][0-9]{4}' >/dev/null; then
  echo "leakcheck: an email, phone number or tailnet IP is in the staged changes (fictional data: use example.com / 555-01xx)"; bad=1
fi
command -v gitleaks >/dev/null && { gitleaks protect --staged --no-banner --log-level error || bad=1; }
exit $bad
