#!/bin/sh
# One-command install (read it first if you like; it only clones and links):
#   curl -fsSL https://raw.githubusercontent.com/angelbotto/alma/main/install.sh | sh
# Clones (or updates) alma into ~/.local/share/alma and links `alma` into ~/.local/bin. Installs nothing else and
# needs no root. Options: --dir DIR, --bin DIR, --from PATH_OR_URL (a local checkout or another git URL).
set -eu

REPO="https://github.com/angelbotto/alma"
DIR="${XDG_DATA_HOME:-$HOME/.local/share}/alma"
BIN="$HOME/.local/bin"
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR="$2"; shift 2 ;;
    --bin) BIN="$2"; shift 2 ;;
    --from) REPO="$2"; shift 2 ;;
    *) echo "alma install: unknown option $1" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }
fail() { printf 'alma install: %s\n' "$*" >&2; exit 1; }

command -v git >/dev/null 2>&1 || fail "git is required"
PY=""
for p in python3.13 python3.12 python3.11 python3; do
  if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$p"; break; fi
done
[ -n "$PY" ] || fail "Python 3.11 or newer is required"

if [ -d "$DIR/.git" ]; then
  say "Updating $DIR"
  git -C "$DIR" pull --ff-only --quiet
else
  say "Cloning alma into $DIR"
  mkdir -p "$(dirname "$DIR")"
  git clone --quiet --depth 1 "$REPO" "$DIR"
fi

mkdir -p "$BIN"
ln -sf "$DIR/bin/alma" "$BIN/alma"
say "Linked $BIN/alma"

case ":$PATH:" in
  *":$BIN:"*) ;;
  *) say "Add $BIN to your PATH, e.g.:  echo 'export PATH=\"$BIN:\$PATH\"' >> ~/.profile" ;;
esac

if ! command -v claude >/dev/null 2>&1 && ! command -v codex >/dev/null 2>&1; then
  say "Note: install and log in to at least one engine: Claude Code (claude) or Codex (codex)."
fi

say ""
say "Next:"
say "  alma create lumen       # a first agent, from examples/toy, in \${ALMA_HOME:-~/Agents}"
say "  alma lumen send \"hi\""
