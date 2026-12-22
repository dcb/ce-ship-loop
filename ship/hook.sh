#!/bin/sh
# The commit hook of `ship` (CONTRACT.md, section 7). `ship status` puts it back when it is replaced.
# The line below makes the older tool replace this file without complaint, instead of refusing to open its run:
# installed by ship-loop plan-guard
tool=@TOOL@
if [ -f "$tool" ]; then
  SHIP_STATE=@STATE@ python3 -B "$tool" </dev/null
  answer=$?
  [ "$answer" -eq 9 ] && exit 1
  [ "$answer" -eq 0 ] || echo "ship: the commit hook could not look at its runs, so it did not check this commit." >&2
else
  echo "ship: $tool is missing, so this commit was not checked. \`ship status\` repairs the hook." >&2
fi
[ -x "$0.before-ship" ] && exec "$0.before-ship" "$@"
exit 0
