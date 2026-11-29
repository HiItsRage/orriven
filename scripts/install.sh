#!/usr/bin/env sh
# Orriven one-line installer for Linux & macOS.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/HiItsRage/orriven/main/scripts/install.sh | bash
set -eu

REPO="HiItsRage/orriven"
VERSION="${ORRIVEN_VERSION:-latest}"
EXTRAS="${ORRIVEN_EXTRAS:-all}"
SOURCE="${ORRIVEN_INSTALL_SOURCE:-auto}"

usage() {
  cat <<'EOF'
Orriven Installer (Linux & macOS)

Options:
  --version <ver>       Install a specific version (default: latest)
  --extras <name>       PyPI extras: all (default), none, vectors, mcp, docker
  --source <mode>       Install source: auto (default), native, pypi
  -h, --help            Show this help message
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --version)
      VERSION="$2"
      shift 2
      ;;
    --extras)
      EXTRAS="$2"
      shift 2
      ;;
    --source)
      SOURCE="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      printf 'Unknown option: %s\n' "$1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

log() {
  printf '==> %s\n' "$1"
}

warn() {
  printf 'warning: %s\n' "$1" >&2
}

fail() {
  printf 'error: %s\n' "$1" >&2
  exit 1
}

fetch_text() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$1"
  elif command -v wget >/dev/null 2>&1; then
    wget -qO- "$1"
  else
    fail "curl or wget is required."
  fi
}

download_file() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then
    wget -qO "$2" "$1"
  else
    fail "curl or wget is required."
  fi
}

url_exists() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsIL -o /dev/null "$1" 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then
    wget -q --spider "$1" 2>/dev/null
  else
    return 1
  fi
}

detect_os() {
  case "$(uname -s)" in
    Linux*) printf 'linux' ;;
    Darwin*) printf 'darwin' ;;
    *) fail "Unsupported OS: $(uname -s)" ;;
  esac
}

detect_arch() {
  case "$(uname -m)" in
    x86_64|amd64) printf 'x86_64' ;;
    arm64|aarch64) printf 'arm64' ;;
    *) uname -m ;;
  esac
}

verify_sha256() {
  file_path="$1"
  file_name="$2"
  sums_file="$3"
  [ -f "$sums_file" ] || return 0
  expected=$(grep -E "[[:space:]](\./)?${file_name}\$" "$sums_file" | awk '{print $1}' | head -n 1 || true)
  [ -n "$expected" ] || return 0
  if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum "$file_path" | awk '{print $1}')
  elif command -v shasum >/dev/null 2>&1; then
    actual=$(shasum -a 256 "$file_path" | awk '{print $1}')
  else
    warn "No sha256sum/shasum tool found; skipping checksum verification."
    return 0
  fi
  if [ "$actual" != "$expected" ]; then
    fail "Checksum mismatch for ${file_name} (expected ${expected}, got ${actual})"
  fi
  log "Verified SHA256 checksum for ${file_name}"
}

extract_asset_url() {
  json_text="$1"
  pattern="$2"
  printf '%s' "$json_text" \
    | tr ',' '\n' \
    | grep -E '"browser_download_url":[[:space:]]*"[^"]*'"${pattern}"'"' \
    | head -n 1 \
    | sed -E 's/.*"browser_download_url":[[:space:]]*"([^"]+)".*/\1/'
}

install_native() {
  os_name="$1"
  arch_name="$2"
  ver_clean="${VERSION#v}"
  if [ "$VERSION" = "latest" ]; then
    api_url="https://api.github.com/repos/${REPO}/releases/latest"
  else
    api_url="https://api.github.com/repos/${REPO}/releases/tags/v${ver_clean}"
  fi

  release_json=$(fetch_text "$api_url" 2>/dev/null || true)
  [ -n "$release_json" ] || return 1

  tmp_dir=$(mktemp -d)
  trap 'rm -rf "$tmp_dir"' EXIT

  sums_url=$(extract_asset_url "$release_json" 'SHA256SUMS\.txt')
  sums_path="${tmp_dir}/SHA256SUMS.txt"
  if [ -n "$sums_url" ]; then
    download_file "$sums_url" "$sums_path" 2>/dev/null || true
  fi

  if [ "$os_name" = "linux" ] && command -v dpkg >/dev/null 2>&1; then
    deb_arch="$arch_name"
    [ "$arch_name" = "x86_64" ] && deb_arch="amd64"
    deb_url=$(extract_asset_url "$release_json" "orriven_[^/]+_${deb_arch}\\.deb")
    if [ -n "$deb_url" ]; then
      deb_name=$(basename "$deb_url")
      deb_file="${tmp_dir}/${deb_name}"
      log "Downloading Debian package ${deb_name}..."
      download_file "$deb_url" "$deb_file"
      verify_sha256 "$deb_file" "$deb_name" "$sums_path"
      if [ "$(id -u)" -eq 0 ]; then
        dpkg -i "$deb_file"
        return 0
      elif command -v sudo >/dev/null 2>&1 && [ -t 0 ]; then
        sudo dpkg -i "$deb_file"
        return 0
      elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
        sudo -n dpkg -i "$deb_file"
        return 0
      fi
    fi
  fi

  tgz_url=$(extract_asset_url "$release_json" "orriven-v[^/]+-${os_name}-${arch_name}\\.tar\\.gz")
  [ -n "$tgz_url" ] || return 1

  tgz_name=$(basename "$tgz_url")
  tgz_file="${tmp_dir}/${tgz_name}"
  log "Downloading standalone bundle ${tgz_name}..."
  download_file "$tgz_url" "$tgz_file"
  verify_sha256 "$tgz_file" "$tgz_name" "$sums_path"

  data_root="${XDG_DATA_HOME:-$HOME/.local/share}/orriven"
  bin_dir="$HOME/.local/bin"
  rm -rf "$data_root"
  mkdir -p "$data_root" "$bin_dir"
  tar -xzf "$tgz_file" -C "$tmp_dir"
  if [ ! -x "${tmp_dir}/orriven/orriven" ]; then
    fail "Unexpected archive layout in ${tgz_name}"
  fi
  mv "${tmp_dir}/orriven"/* "$data_root"/
  ln -sf "${data_root}/orriven" "${bin_dir}/orriven"
  export PATH="${bin_dir}:$PATH"
  log "Installed standalone Orriven binary to ${bin_dir}/orriven"
  return 0
}

install_via_pypi() {
  ver_clean="${VERSION#v}"
  if [ "$VERSION" = "latest" ]; then
    pypi_url="https://pypi.org/pypi/orriven/json"
  else
    pypi_url="https://pypi.org/pypi/orriven/${ver_clean}/json"
  fi

  if ! url_exists "$pypi_url"; then
    return 1
  fi

  if ! command -v uv >/dev/null 2>&1; then
    log "Bootstrapping isolated Python package runner (uv)..."
    fetch_text "https://astral.sh/uv/install.sh" | sh
    export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  fi
  command -v uv >/dev/null 2>&1 || fail "Failed to locate uv after bootstrap."

  if [ -z "$EXTRAS" ] || [ "$EXTRAS" = "none" ]; then
    pkg_spec="orriven"
  else
    pkg_spec="orriven[${EXTRAS}]"
  fi
  if [ "$VERSION" != "latest" ]; then
    pkg_spec="${pkg_spec}==${ver_clean}"
  fi

  log "Installing ${pkg_spec} from PyPI..."
  uv tool install --python 3.13 --upgrade "$pkg_spec"
  uv tool update-shell >/dev/null 2>&1 || true
  export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
  return 0
}

OS_NAME=$(detect_os)
ARCH_NAME=$(detect_arch)

installed=0
if [ "$SOURCE" = "native" ]; then
  if install_native "$OS_NAME" "$ARCH_NAME"; then
    installed=1
  else
    fail "No standalone native release found for ${OS_NAME}/${ARCH_NAME}."
  fi
elif [ "$SOURCE" = "pypi" ]; then
  if install_via_pypi; then
    installed=1
  else
    fail "Orriven package not found on PyPI."
  fi
else
  if install_native "$OS_NAME" "$ARCH_NAME"; then
    installed=1
  elif install_via_pypi; then
    installed=1
  else
    fail "Could not find a published GitHub Release or PyPI package for ${REPO}."
  fi
fi

if [ "$installed" -eq 1 ]; then
  if command -v orriven >/dev/null 2>&1; then
    orriven --version || true
  elif [ -x "$HOME/.local/bin/orriven" ]; then
    "$HOME/.local/bin/orriven" --version || true
    warn "Add ~/.local/bin to your PATH to run 'orriven' directly in new shells."
  fi
  printf '\nRun:\n  orriven           # Start terminal workbench\n  orriven ui --open # Open web workbench & Simulation Lab\n'
fi
