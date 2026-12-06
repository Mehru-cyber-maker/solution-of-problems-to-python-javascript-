#!/usr/bin/env bash
# One-shot setup of a demo machine: Ubuntu 24.04 under WSL 2 on Windows (or plain Ubuntu 24.04).
# Run it from the repository root, inside the Linux file system (not /mnt/c):
#
#   scripts/setup_wsl.sh                 everything, then an unattended demo as a smoke test
#   scripts/setup_wsl.sh --no-smoke      skip the smoke test
#   scripts/setup_wsl.sh --no-docker     no Docker Engine (point E2E_DATABASE_URL at another PostgreSQL)
#   scripts/setup_wsl.sh --with-video    also install Chromium for `make demo-video`
#
# Safe to run again: every step checks first and skips what is already there. It installs:
#   apt: git make curl build-essential redis-server python3-venv (and Docker Engine from Docker's
#        own apt repository, with the compose plugin)
#   Python 3.11 via uv (into ~/.local), Node 20 from nodejs.org (checksum-verified, into ~/.local)
# then runs `make setup`, writes .env (scripts/make_env.py), starts PostgreSQL (TimescaleDB +
# pgvector) with docker compose, trains the model into models/current, and builds the web UI.
# Details and the Windows side: docs/laptop-setup.md.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
NODE_MAJOR=20
LOCAL="$HOME/.local"
WORK="${XDG_CACHE_HOME:-$HOME/.cache}/dronenet-setup"

docker_on=1 smoke=1 video=0
for arg in "$@"; do
  case "$arg" in
    --no-docker) docker_on=0 ;;
    --no-smoke) smoke=0 ;;
    --with-video) video=1 ;;
    -h | --help) sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "setup: unknown option $arg" >&2; exit 2 ;;
  esac
done

step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
SUDO=""
[ "$(id -u)" -eq 0 ] || SUDO="sudo"

case "$ROOT" in
  /mnt/*) echo "setup: $ROOT is on the Windows drive. Clone into the Linux file system (cd ~)" \
               "instead: it is much faster, and file modes and line endings stay correct." >&2
          exit 2 ;;
esac
if grep -q $'\r' scripts/demo.sh; then
  echo "setup: the checkout has Windows (CRLF) line endings. Clone it inside WSL with git." >&2
  exit 2
fi

mkdir -p "$LOCAL/bin" "$WORK"
export PATH="$LOCAL/bin:$PATH"
if ! grep -qs 'dronenet-setup' "$HOME/.bashrc"; then
  printf '\n# dronenet-setup: uv and Node in ~/.local/bin\nexport PATH="$HOME/.local/bin:$PATH"\n' \
    >> "$HOME/.bashrc"
fi

step "System packages"
pkgs=(git make curl ca-certificates build-essential redis-server python3-venv xz-utils)
missing=()
for p in "${pkgs[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
if [ ${#missing[@]} -gt 0 ]; then
  $SUDO apt-get update
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
else
  echo "already installed"
fi
# The demo starts its own redis-server; the distribution's service would hold port 6379, which the
# compose Redis publishes.
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
  $SUDO systemctl disable --now redis-server >/dev/null 2>&1 || true
else
  $SUDO service redis-server stop >/dev/null 2>&1 || true
fi

step "Python 3.11 (uv)"
if ! command -v uv >/dev/null 2>&1; then
  python3 -m venv "$WORK/uv-venv"
  "$WORK/uv-venv/bin/pip" install --quiet uv
  ln -sf "$WORK/uv-venv/bin/uv" "$LOCAL/bin/uv"
fi
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import sys; assert sys.version_info[:2] == (3, 11)'; then
  uv venv --seed --python 3.11 .venv
fi
.venv/bin/python --version

step "Node $NODE_MAJOR"
if ! command -v node >/dev/null 2>&1 || [ "$(node -p 'process.versions.node.split(".")[0]')" != "$NODE_MAJOR" ]; then
  base="https://nodejs.org/dist/latest-v$NODE_MAJOR.x"
  curl -fsSL "$base/SHASUMS256.txt" -o "$WORK/SHASUMS256.txt"
  tarball="$(grep -o "node-v[0-9.]*-linux-x64.tar.xz" "$WORK/SHASUMS256.txt" | head -n 1)"
  curl -fsSL "$base/$tarball" -o "$WORK/$tarball"
  (cd "$WORK" && grep " $tarball\$" SHASUMS256.txt | sha256sum -c -)
  rm -rf "$LOCAL/node" && mkdir -p "$LOCAL/node"
  tar -xJf "$WORK/$tarball" -C "$LOCAL/node" --strip-components=1
  for b in node npm npx; do ln -sf "$LOCAL/node/bin/$b" "$LOCAL/bin/$b"; done
  hash -r
fi
node --version

DOCKER=(docker)
if [ "$docker_on" = 1 ]; then
  step "Docker Engine + compose plugin"
  if ! command -v docker >/dev/null 2>&1; then
    $SUDO install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | $SUDO tee /etc/apt/keyrings/docker.asc >/dev/null
    $SUDO chmod a+r /etc/apt/keyrings/docker.asc
    codename="$(. /etc/os-release && echo "$VERSION_CODENAME")"
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $codename stable" \
      | $SUDO tee /etc/apt/sources.list.d/docker.list >/dev/null
    $SUDO apt-get update
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y \
      docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    [ -n "$SUDO" ] && $SUDO usermod -aG docker "$USER"
  fi
  if ! $SUDO docker info >/dev/null 2>&1; then
    if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
      $SUDO systemctl enable --now docker || true
    else
      $SUDO service docker start || true
    fi
    for _ in $(seq 1 30); do $SUDO docker info >/dev/null 2>&1 && break; sleep 1; done
    if ! $SUDO docker info >/dev/null 2>&1; then
      echo "setup: Docker is installed but did not start. In WSL, turn systemd on: add the two lines" >&2
      echo "       [boot] and systemd=true to /etc/wsl.conf, run 'wsl --shutdown' in PowerShell," >&2
      echo "       reopen Ubuntu and run this script again (docs/laptop-setup.md, Troubleshooting)." >&2
      exit 1
    fi
  fi
  # A new docker group membership needs a new login; until then use sudo.
  docker info >/dev/null 2>&1 || DOCKER=($SUDO docker)
  "${DOCKER[@]}" compose version
fi

step "Python and web dependencies (make setup)"
make setup

step ".env with fresh secrets"
.venv/bin/python scripts/make_env.py

if [ "$docker_on" = 1 ]; then
  step "PostgreSQL 16 + TimescaleDB + pgvector (docker compose)"
  "${DOCKER[@]}" compose up -d --wait postgres
fi

step "Model bundle (models/current)"
if [ -f models/current/metadata.json ]; then
  echo "already trained: models/current"
else
  # The pipeline's dataset card goes to a scratch path, so docs/dataset_card.md stays as committed.
  make -C ml data dataset train PYTHON="$ROOT/.venv/bin/python" CARD="$WORK/dataset_card.md"
fi

step "Web UI build (live mode, API on 127.0.0.1:8000)"
make -C web build-live E2E_LIVE_API_PORT=8000

if [ "$video" = 1 ]; then
  step "Chromium for make demo-video"
  (cd web && npx playwright install --with-deps chromium)
fi

if [ "$smoke" = 1 ] && [ "$docker_on" = 1 ]; then
  step "Smoke test: the demo, unattended"
  scripts/demo.sh --auto --normal-s 8 < /dev/null
fi

step "Done"
cat <<'EOF'
Present the demo (two terminals, both in this directory):
  1) make -C web demo-web            the web UI on http://127.0.0.1:3000 (open it in the Windows browser)
  2) make demo                       the scripted demo; it prints the admin sign-in for the web UI
Before each run: docker compose up -d postgres   (after a reboot)
Fallbacks: docs/demo-fallback.md (plan B: make demo-video; plan C: the UI on mock data).
EOF
