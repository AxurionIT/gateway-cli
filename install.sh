#!/usr/bin/env bash
set -euo pipefail
main() (
  VERSION='1.3.0-beta.1'
  base="https://github.com/AxurionIT/gateway-cli/releases/download/v$VERSION"
  offline=false
  setup=true
  for arg in "$@"; do
    case "$arg" in
      --offline) offline=true ;;
      --no-setup) setup=false ;;
      *) echo "Unknown option: $arg" >&2; exit 2 ;;
    esac
  done
  case "$(uname -s)" in
    Linux) os=linux ;;
    Darwin) os=darwin ;;
    *) echo "Use install.ps1 on Windows." >&2; exit 1 ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64) arch=x64 ;;
    arm64|aarch64) arch=arm64 ;;
    *) echo "Unsupported architecture" >&2; exit 1 ;;
  esac
  umask 077
  tmp=$(mktemp -d)
  trap 'rm -rf -- "$tmp"' EXIT
  dist=''
  if [[ -f "${BASH_SOURCE[0]:-}" ]]; then
    dist="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/dist"
  fi
  fetch_asset() {
    local name=$1 expected actual
    if [[ -n "$dist" && -f "$dist/$name" ]]; then
      cp "$dist/$name" "$dist/$name.sha256" "$tmp/"
    elif $offline; then
      echo "Missing offline asset: $name" >&2; exit 1
    else
      for file in "$name" "$name.sha256"; do
        curl -fsSL --proto '=https' --proto-redir '=https' --retry 2 "$base/$file" -o "$tmp/$file"
      done
    fi
    read -r expected _ < "$tmp/$name.sha256"
    if command -v sha256sum >/dev/null; then actual=$(sha256sum "$tmp/$name")
    else actual=$(shasum -a 256 "$tmp/$name"); fi
    [[ "$expected" =~ ^[0-9a-f]{64}$ && "${actual%% *}" == "$expected" ]] || { echo "Invalid SHA-256: $name" >&2; exit 1; }
  }
  name="axurion-runtime-$os-$arch"
  fetch_asset "$name"
  fetch_asset gateway-cli.pyz
  dir="${AXURION_HOME:-${XDG_CONFIG_HOME:-$HOME/.config}/axurion}/runtime"
  mkdir -p "$dir"
  runner="$dir/$name-$VERSION"
  stage=$(mktemp "$dir/.install-XXXXXX")
  cp "$tmp/$name" "$stage"
  chmod 700 "$stage"
  mv -f "$stage" "$runner"
  args=(install --refresh-launcher)
  if $offline; then args+=(--offline); fi
  if $setup; then
    if [[ ! -t 0 ]] && ( : </dev/tty ) 2>/dev/null; then exec </dev/tty; fi
    if [[ -t 0 ]]; then args+=(--setup)
    else echo "Run axurion setup in a terminal."; fi
  fi
  "$runner" "$tmp/gateway-cli.pyz" "${args[@]}"
)
main "$@"
