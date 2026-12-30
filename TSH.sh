#!/usr/bin/env bash
# Starts TournamentStreamHelper. Nothing needs to be installed: uv (the Python manager) is
# downloaded into .tools, and it downloads Python and the packages.

# The folder this script is in, following symlinks
SOURCE=${BASH_SOURCE[0]}
while [ -L "$SOURCE" ]; do
  DIR=$(cd -P "$(dirname "$SOURCE")" && pwd)
  SOURCE=$(readlink "$SOURCE")
  [[ $SOURCE != /* ]] && SOURCE=$DIR/$SOURCE
done
DIR=$(cd -P "$(dirname "$SOURCE")" && pwd)
cd "$DIR" || exit 1

export UV_PYTHON_INSTALL_DIR="$DIR/.tools/python"
export UV_PYTHON_PREFERENCE=only-managed

TSH_UV="$DIR/.tools/uv"
if [ ! -x "$TSH_UV" ]; then
  TSH_UV=$(command -v uv)
fi
if [ -z "$TSH_UV" ]; then
  echo "Downloading uv..."
  curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$DIR/.tools" sh || exit 1
  TSH_UV="$DIR/.tools/uv"
fi
export TSH_UV

exec "$TSH_UV" run --no-project scripts/launch.py "$@"
