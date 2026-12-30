#!/bin/bash
set -euo pipefail
export UV_NO_MODIFY_PATH=1

cd "$(dirname "$0")/.."
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "正在安装 uv…"
  curl -fsSL https://astral.sh/uv/install.sh | sh
fi
if ! command -v uv >/dev/null; then
  echo "未找到 uv，请检查网络，或安装 uv 后重新运行。" >&2
  exit 1
fi

# Create a new file locally, even when updating a previously downloaded copy.
launcher="$(mktemp ./Canvas-KB.command.XXXXXX)"
trap 'rm -f "$launcher"' EXIT
printf '%s\n' '#!/bin/bash' \
  'set -e' \
  'cd "$(dirname "$0")"' \
  'export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"' \
  'exec uv run --frozen --no-dev canvas-kb' > "$launcher"
chmod 755 "$launcher"
mv -f "$launcher" ./Canvas-KB.command
echo "以后可双击 $PWD/Canvas-KB.command 启动。"
exec ./Canvas-KB.command
