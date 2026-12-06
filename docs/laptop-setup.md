# Setting up the demo laptop (Windows + WSL 2)

The services are Linux programs: the sensor uses host networking, and every script is bash. On Windows they
run in **WSL 2 with Ubuntu 24.04**, with Docker Engine installed inside Ubuntu (not Docker Desktop). The web
UI is opened in the normal Windows browser: WSL forwards `127.0.0.1` ports to Windows.

What runs in the demo (plan A in `docs/demo-fallback.md`):
- **in Docker:** PostgreSQL 16 + TimescaleDB + pgvector only;
- **as local processes** started by `make demo`: Redis, the sensor proxy, ML inference and the backend;
- **simulated by the demo:** the drones and the GCS. PX4 SITL is not needed.

## Requirements
- Windows 10 22H2 or Windows 11, with virtualisation enabled in the BIOS/UEFI (Task Manager → Performance →
  CPU → "Virtualization: Enabled").
- 16 GB RAM recommended (8 GB works, but training is slower), 25 GB free disk, 4+ CPU cores.
- Internet access during setup (apt, PyPI, npm, nodejs.org, Docker Hub). The demo itself runs offline.
- No API key needed: the agent uses the offline reference analyst. To use the Anthropic API instead, export
  your key as `ANTHROPIC_API_KEY` and run `python3 scripts/make_env.py --force` after setup.

## 1. Windows side (once, about 10 min, needs an administrator)
1. Open **PowerShell as administrator** and run:
   ```powershell
   wsl --install -d Ubuntu-24.04
   ```
2. Restart Windows when asked.
3. Ubuntu opens by itself after the restart (or start "Ubuntu 24.04" from the Start menu). Choose a Linux
   user name and password, and remember it: `sudo` asks for it.
4. Check, in PowerShell: `wsl -l -v` shows `Ubuntu-24.04` with `VERSION 2`.

## 2. Ubuntu side (once, about 30 min, mostly unattended)
In the Ubuntu terminal:
```bash
cd ~
git clone -b phase-10-demo https://github.com/Mehru-cyber-maker/solution-of-problems-to-python-javascript-.git sentinel
cd sentinel
scripts/setup_wsl.sh
```
Clone inside the Linux file system (`~`), not under `/mnt/c`. The script refuses `/mnt/c`, because it is slow
there and line endings and file modes break.

`scripts/setup_wsl.sh` checks each step first, so it is safe to run again after a failure. It:
1. installs the apt packages (git, make, build tools, redis-server, python3-venv);
2. installs Python 3.11 with uv, and Node 20 from nodejs.org (the download is checked against its SHA-256);
3. installs Docker Engine and the compose plugin from Docker's apt repository, and adds you to the `docker` group;
4. runs `make setup` (`.venv` with every service, and the web dependencies);
5. writes `.env` with fresh random secrets (`scripts/make_env.py`). The admin sign-in for the compose stack
   is printed once and is also in `.env`;
6. starts PostgreSQL with `docker compose up -d --wait postgres`;
7. trains the model into `models/current`. This takes about 6 min on 4 cores, and `docs/` is not changed;
8. builds the web UI in live mode;
9. runs the demo once, unattended (`scripts/demo.sh --auto`), as a smoke test.

It ends with "Done" and the two commands below. After it, close and reopen the Ubuntu terminal once, so the
`docker` group and the PATH change apply.

## 3. Presenting
Open two Ubuntu terminals, both in `~/sentinel`:
```bash
docker compose up -d postgres    # once after each Windows restart
make -C web demo-web              # terminal 1: the web UI on http://127.0.0.1:3000
make demo                         # terminal 2: the scripted demo
```
- Open **http://127.0.0.1:3000** in the Windows browser. Use exactly `127.0.0.1`, not `localhost`: the
  backend only accepts that origin.
- `make demo` prints a throw-away admin sign-in at step 1. Sign in with it in the web UI, then approve the
  block in the UI at step 6 (or press Enter in the terminal).
- Options: `make demo ARGS="--pace 6"` (pause after each step), `make demo ARGS="--auto"` (no presenter).
- Fallbacks (plan B video, plan C mock UI) and the timed script: `docs/demo-fallback.md`.

## Troubleshooting
| Symptom | Fix |
|---|---|
| `demo: UDP ports ... are in use` | Something else holds the MAVLink ports: `docker compose stop sensor`, close QGroundControl or PX4 SITL, or wait for an earlier demo to exit. `make demo-reset` cleans up after an interrupted run. |
| `demo: port 8000 is in use` | `docker compose stop backend` (the compose backend), or `make demo ARGS="--backend-port 8001"` together with `make -C web demo-web DEMO_API_PORT=8001`. |
| `docker: permission denied` | Open a new Ubuntu terminal (the `docker` group applies to new logins), or prefix with `sudo`. |
| Docker not running after a restart | `sudo service docker start` (or `sudo systemctl start docker`). |
| `setup: Docker is installed but did not start` | Turn systemd on in WSL: put `[boot]` and `systemd=true` on two lines in `/etc/wsl.conf` (`sudo nano /etc/wsl.conf`), run `wsl --shutdown` in PowerShell, reopen Ubuntu, and run `scripts/setup_wsl.sh` again. |
| The Windows browser cannot open 127.0.0.1:3000 | `wsl --shutdown` in PowerShell, reopen Ubuntu, start again. On Windows 11 you can also add `networkingMode=mirrored` under `[wsl2]` in `%UserProfile%\.wslconfig`. |
| `make setup` or training runs out of memory | Under `[wsl2]` in `%UserProfile%\.wslconfig`, set `memory=8GB` (or more), then run `wsl --shutdown`. |

## The full compose stack (optional)
`make demo ARGS="--stack compose --simulate-peers"` runs the same demo on the Docker images instead of local
processes. It needs `docker compose --profile sensor --profile ml up -d --build` first. **It does not start
on a fresh machine today:** the `minio/minio` images left Docker Hub. ADR-0019 lists the replacements; until
one is chosen, use the CI override:
```bash
export COMPOSE_FILE=docker-compose.yml:scripts/ci/compose.no-minio.yml
docker compose --profile sensor --profile ml up -d --build --wait
make demo ARGS="--stack compose --simulate-peers --auto"
```
The CI job `compose-stack` runs exactly this. Plan A does not depend on it.

## Verified
- In a clean `ubuntu:24.04` container, as a sudo user: `scripts/setup_wsl.sh --no-docker --no-smoke` passed in
  8 min (Python 3.11 through uv, Node 20, `make setup`, `.env`, model, web build). The Docker Engine step was
  run on its own: the packages installed, but the daemon cannot start in a nested container.
- In the cloud container (Ubuntu 24.04):
  - the Docker images built and the stack started from a `make_env.py` `.env`;
  - `make demo` on the compose PostgreSQL passed;
  - `make demo ARGS="--stack compose --simulate-peers --auto"` passed.
- **Not verified:** WSL itself, and the Windows browser reaching WSL. Those can only be tested on the laptop.
