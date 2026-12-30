#!/bin/bash
# Downloads the tested OpenCode version for this machine and checks that it is the right file.
# Usage: ./get-opencode.sh <where to save the program>
set -euo pipefail
target=${1:?usage: ./get-opencode.sh <where to save the program>}
version=2.7.0
case "$(uname -m)" in
  aarch64 | arm64) name=arm64 sum=15ed34ebf68256a86b808ccbd99d32e9ab654186487c06d8199acb662edb498a ;;
  x86_64) name=x64 sum=da3079ad0a80fa2c4c751ac5a14e1d6f7877f2529cbc417a039fe563e7171c60 ;;
  *) echo "there is no tested OpenCode for $(uname -m)" >&2; exit 1 ;;
esac
folder=$(mktemp -d)
trap 'rm -rf "$folder"' EXIT
curl -fsSL --retry 3 -o "$folder/opencode.tar.gz" \
  "https://github.com/anomalyco/opencode/releases/download/v$version/opencode-linux-$name.tar.gz"
echo "$sum  $folder/opencode.tar.gz" | sha256sum -c --quiet
tar -xzf "$folder/opencode.tar.gz" -C "$folder" opencode
install -D -m 755 "$folder/opencode" "$target"
echo "OpenCode $version saved to $target"
