# Demo day: the 3-minute demo and its fallbacks

The demo shows one attack end to end: normal flight, a command-injection attack, the red packets, the
alert, the agent's explanation, the human approval, the block, and the attack stopping. There are three
ways to show it. Decide which one before the session starts, not during it.

| Plan | What runs | Needs | Use it when |
|---|---|---|---|
| **A** live | `make demo` (local stack) or `make demo ARGS="--stack compose"` (PX4 SITL) + the live web UI | PostgreSQL, Redis, the model bundle; PX4 SITL + Docker for `compose` | the rehearsal on the presenting laptop passed in the last hour |
| **B** video | `web/demo-video/sentinel-demo.webm`, recorded by `make demo-video` | a video player | plan A failed its rehearsal, or fails on stage |
| **C** mock UI | the web UI on mock data (`make -C web serve`), clicked by hand | Node only, no backend, no network | the video cannot be played, or the examiners want to explore |

Every figure in the narration below comes from `docs/evaluation.md` (e2e run `e2e-20261205T190444Z-a4dd`) or from
what the demo prints during the run. Do not quote any other number.

## Before the day

1. Set the laptop up with [`docs/laptop-setup.md`](laptop-setup.md) (Windows: WSL 2 + `scripts/setup_wsl.sh`).
2. Rehearse on **the laptop you will present with**, with the same power settings, display and network. A
   rehearsal on another machine proves nothing about this one.
3. Run `make demo ARGS="--auto"` until it passes twice in a row. It exits 0 only if every step happened.
4. Record the fallback video with `make demo-video` and play it once, start to finish, on the presenting laptop.
   Keep a second copy on a USB stick.
5. Check plan C: `make -C web serve`, open <http://127.0.0.1:3100>, sign in as `admin@demo.sentinel` /
   `demo-admin` (mock data only, no backend), and approve one block on the Alerts page.
6. Turn off notifications, sleep and screen savers. Set the terminal font to at least 18 pt.

## 30 minutes before

```sh
# terminal 1: the live web UI for the local stack (http://127.0.0.1:3000)
make -C web demo-web
# terminal 2: one unattended run, as a check (about 30 s), then clean up
make demo ARGS="--auto --normal-s 8"
make demo-reset
```

If the check fails, read the step it names, fix it once, and run the check again. If it fails twice, go to
plan B. Do not debug in front of the examiners.

For the PX4 SITL variant: `docker compose --profile sensor --profile ml up -d`, start PX4
(`make px4_sitl gz_x500`) and the GCS as in `docs/demo.md` option B, then `make demo ARGS="--stack compose --auto"`.

## Plan A: the live demo (3 minutes)

Start it:

```sh
make demo ARGS="--pace 6"        # local stack; add "--stack compose" for PX4 SITL
```

The script prints each step as `[mm:ss] step n/8`. It pauses at step 6 until you approve. Keep the web UI
open beside the terminal, signed in as the admin (the script prints a single-use admin account for the
local stack).

| Time | Step | Show | Say |
|---|---|---|---|
| 0:00 | 1 stack | terminal | "Sentinel sits inline between the drones and their ground station. Every MAVLink packet goes through this proxy." |
| 0:15 | 2 normal flight | Live airspace: cyan packets | "Normal flight: three drones and the GCS. The sensor decodes every message. No alerts." |
| 0:40 | 3 attack | Live airspace | "Now an attacker on another port sends unsigned COMMAND_LONG frames with a system ID nobody registered." |
| 0:50 | 4 alert | red packets with a warning icon; the alert | "Detected. The script printed the latency of this run. Across 20 recorded runs of this attack, p95 was 2.7 ms, and the worst attack type had p95 180 ms, against a 500 ms target." |
| 1:10 | 5 agent | Alerts page: the agent timeline | "Sentinel, the AI analyst, pulled the packets and traffic statistics with its tools. Every claim cites a message ID, and a checker verifies every number. It recommends a block, but it cannot block: it can only ask." |
| 1:40 | 6 approval | Alerts page: *Approve block* | "The block target comes from the evidence packets, never from the model's text. I approve it with a reason, and that goes into the append-only audit log." |
| 2:05 | 7 block | the block card | "The backend alone writes the control message. The proxy applied it in the time the script just printed; in the e2e run, every block applied in under 0.1 s." |
| 2:20 | 8 traffic stops | terminal | "The attacker sends again: every frame is dropped, and the drone's own traffic keeps flowing. In the e2e run, 0 of 153,233 legitimate packets were lost." |
| 2:45 | wrap-up | Drone anatomy | "This is the flight controller the attack targeted, with its threats and mitigations. The figures shown here come from the evaluation." |

To approve without the mouse, type a reason in the terminal and press Enter. That approves through the same
API, as the admin.

After the demo, press Ctrl-C if you used `--hold`, then run `make demo-reset`. Each run picks an attacker port
with no active block, so the demo can be run again straight away.

## Plan B: the recorded video (about 45 s, captioned)

`make demo-video` records a captioned walkthrough on mock data with Playwright, 1280×720:
landing → live airspace (the attack's red packets, *Malicious only*) → the alert and its evidence → the agent's
investigation → approval with a reason → active block → drone anatomy and its detection figures.

Play it full-screen and narrate over it with the plan A lines from 0:15 onwards. The captions number the steps
1/6 to 6/6. Say plainly that this is a recording, made on mock data.

If the video player fails, open the file in Chromium: drag it into a tab.

## Plan C: the mock-data UI (no backend)

```sh
make -C web serve                # http://127.0.0.1:3100, NEXT_PUBLIC_DATA_SOURCE=mock
```

Sign in as `admin@demo.sentinel` / `demo-admin`. The in-browser mock backend starts the injection attack 6 s
after sign-in, so the airspace shows it without any service running. Follow the same path as the video:
**Live airspace** → **Alerts** (filter *Awaiting approval*, *Command injection*) → **Approve block** → **Drone
anatomy**. Say plainly that the data is simulated in the browser. The live system's numbers are in
`docs/evaluation.md`.

## If something goes wrong on stage

| Symptom | Do this |
|---|---|
| `demo: set E2E_DATABASE_URL` / `no model bundle` | the environment is not set up: go to plan B |
| step 2 "the sensor saw no traffic" | (compose) PX4 SITL is not running; go to plan B |
| step 4 or 5 times out | go to plan B; afterwards, read `e2e/.work/demo-*/backend.log` |
| the web UI shows the offline banner | the backend stopped: finish in the terminal (press Enter at step 6), or go to plan B |
| the projector cannot show 3D smoothly | add `?render=2d` to the page URL: the 2D view shows the same data |
| no network at all | plan A (local stack) and plan C need no network; the agent uses the offline reference analyst |
