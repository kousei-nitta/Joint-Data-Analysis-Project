#!/bin/bash
# Double-click in Finder. Use the repository directory rather than the caller's cwd.
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd -- "$(dirname -- "$0")" || exit 1
if ! command -v uv >/dev/null 2>&1; then
    printf '%s\n' "uv not found. Install uv 0.13.5 (see docs/context/OS_SETUP.md)."
    read -r -p "Press Enter to close..." _
    exit 1
fi
uv run --locked python scripts/launch_app.py "$@"
result=$?
if [ "$result" -ne 0 ]; then
    printf '%s\n' "Startup failed. Check the message above or docs/context/OS_SETUP.md."
    read -r -p "Press Enter to close..." _
fi
exit "$result"
