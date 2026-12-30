#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root/web"

if ! command -v node >/dev/null || ! command -v npm >/dev/null; then
  for bin in "${CANVAS_KB_NODE_BIN:-}" "$HOME/.local/node/bin" /opt/homebrew/bin /usr/local/bin \
      "$HOME"/.nvm/versions/node/*/bin; do
    if [[ -n "$bin" && -x "$bin/node" && -x "$bin/npm" ]]; then
      export PATH="$bin:$PATH"
      break
    fi
  done
fi
if ! command -v node >/dev/null || ! command -v npm >/dev/null; then
  # Use a pinned temporary Node distribution without changing the user's shell.
  case "$(uname -s)-$(uname -m)" in
    Darwin-arm64) platform=darwin-arm64; sha=a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14 ;;
    Darwin-x86_64) platform=darwin-x64; sha=584e8ea7a28ae61bd74d550c23883026b6febf7c0def35588a0ff62128875272 ;;
    Linux-aarch64) platform=linux-arm64; sha=b6f6681e3560e4d61ffbcd6686e25640624276f4b6b28015647bbeee0fb9a5a8 ;;
    Linux-x86_64) platform=linux-x64; sha=dde10a3a9dc4b3a942ecd0aef322dd9ed3ad869eebe7988cfba8101efd6ea937 ;;
    *) echo "请安装 Node.js LTS 和 npm。" >&2; exit 1 ;;
  esac
  temp="$(mktemp -d)"
  trap 'rm -rf "$temp"' EXIT
  (
    cd "$temp"
    curl -fsSL --retry 2 "https://nodejs.org/dist/v24.24.0/node-v24.24.0-$platform.tar.gz" -o node.tar.gz
    printf '%s  node.tar.gz\n' "$sha" | shasum -a 256 -c -
    tar -xzf node.tar.gz --strip-components=1
  )
  export PATH="$temp/bin:$PATH"
fi

npm ci --no-audit --no-fund
VITE_MOCK=0 npm run build
test -s dist/index.html
# Only replace generated assets after the complete build succeeds.
rsync -a --delete dist/ "$root/src/canvas_kb/static/"
