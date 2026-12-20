# Steam Hidden Games Remover

Removes games from your Steam account in bulk by driving the **native Steam client's own interface**: it right-clicks each game in *Hidden Games* and goes through **Manage → Remove from account → Remove**, exactly as you would by hand.

It's made for cleaning up large accounts with thousands of unwanted licenses (free weekends, demos, soundtracks, giveaway clutter). Hide everything you want gone, start the script, and let it work through the list.

## Why not the web approach?

[Steam-License-Remover](https://github.com/IroN404/Steam-License-Remover) is a well-known alternative: a JavaScript snippet you paste into the browser console on Steam's account licenses page (`store.steampowered.com/account/licenses/`). It works through Steam's web endpoint, which also only handles free licenses but has a **hard rate limit**. In practice that averages about **one removal every 10 minutes** (bursts of ~12, then a long wait). With thousands of games, that means **months** of running: about 11,000 games at ~6 per hour is over 80 days nonstop.

This tool doesn't have that limit. It clicks through the desktop client, which so far hasn't shown that limit: each removal takes **3–5 seconds**, so **10,000 games take roughly 10–14 hours**.

## ⚠️ Read this first

- **Removal is permanent.** Everything in *Hidden Games* is a target, **including paid games** you hid at some point. Although it's important to note that any non-free license (which includes licences you got on a free to keep forever basis) should **NOT** be removable unless you reach for Steam Support. Look through the list first and unhide anything you want to keep, or protect it with `skip.txt` (see below). This script also assumes you did the work of hiding any game you potentially want removed.
- This relies on Steam's internal, undocumented interface. A Steam update can break it at any time.
- Not affiliated with or endorsed by Valve. Use at your own risk.

## Requirements

- Linux (tested on Wayland; X11 works too)
- Python 3.10+
- The Steam desktop client

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

No browser download is needed: Playwright only connects to Steam.

## Setup

1. **Close Steam completely:**
   ```bash
   steam -shutdown
   ```
2. **Start it with debugging enabled:**
   ```bash
   steam -cef-enable-debugging &
   ```
   If that doesn't work in your Steam version, close Steam again and use the file switch instead:
   ```bash
   touch ~/.steam/steam/.cef-enable-remote-debugging
   steam &
   ```
3. **Check that the debug port is local-only:**
   ```bash
   ss -ltnp | grep 8080
   ```
   It must show `127.0.0.1:8080`. If it shows `0.0.0.0` or `*`, anyone on your network could control your Steam client. Don't continue.
4. In Steam, open **View → Hidden Games** and **expand the HIDDEN section** in the left sidebar.

## Usage

```bash
python3 remove.py [--sidebar] [--dry] [--once]
```

| Option | What it does |
|---|---|
| *(none)* | Poster method: works through the main grid of game posters |
| `--sidebar` | Sidebar method: works through the HIDDEN list on the left (recommended) |
| `--dry` | Goes up to the confirmation dialog, shows it, then cancels. Nothing is removed |
| `--once` | Removes exactly one game, then stops |

Options can be combined in any order, for example `--sidebar --dry`.

### Recommended first run

```bash
python3 remove.py --sidebar --dry    # must print "Name found in dialog: True"
python3 remove.py --sidebar --once   # check the HIDDEN count drops by one
python3 remove.py --sidebar          # full run
```

For long runs, start it inside `tmux` so it survives a closed terminal. Don't use the Steam window while it's running.

### Which method?

| | Sidebar (`--sidebar`) | Posters (default) |
|---|---|---|
| Identifies games by | name | App ID (or name if there's no poster art) |
| Checks the dialog names the right game | always | only for tiles without art |
| Games without poster art | handled normally | handled by name |
| Navigation | one column, simple scrolling | grid, lazy-loaded images |

The sidebar method is simpler and has the stronger safety check. Use it unless you have a reason not to.

## Files

| File | Purpose |
|---|---|
| `remove.py` | The script |
| `skip.txt` | Entries never to touch, one per line: game names (sidebar) or App IDs (posters). Non-removable games are added automatically; **add your keepers by hand** |
| `removed.log` | Everything that happened: removals, skips, waits, stops, watchdog actions |

To protect a game under both methods, put both its name (exactly as shown in the sidebar) and its App ID in `skip.txt`.

## How it stays safe

- **It only acts on Hidden Games.** If the sidebar shows any section other than HIDDEN (for example Steam switched to your normal library), it stops clicking and **waits for you** to go back to *View → Hidden Games*. It never navigates by itself.
- **The dialog must name the game** before it clicks Remove (always in sidebar mode). On a mismatch it cancels.
- **Non-removable games** (no *Remove from account* option) are skipped and saved to `skip.txt`.
- **Failed removals** (the game is still there after 10 seconds) are skipped for that run only. **3 failures in a row stop the run**, since that would suggest a limit or a problem.
- Anything unexpected leads to a skip, a wait or a stop, never a click somewhere else.

## Freezes ("Debugger paused in another tab")

Occasionally Steam freezes with this message while the script is connected. You need to restart the script if this happens.

Restarting loses nothing: progress is Steam's own list plus `skip.txt`. Watchdog actions show up in `removed.log` with a `[watchdog]` prefix.

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Done: list empty, bottom reached, or the `--once`/`--dry` run finished |
| `2` | Stopped on purpose; the reason is the last `STOP:` line in `removed.log` |

## Troubleshooting

- **`Waiting for you: …`**: open *View → Hidden Games* and expand HIDDEN. It continues by itself.
- **`Name found in dialog: False`** in a dry run: Steam's dialog text doesn't match the game name. Real removals would all be cancelled, so the name check needs adjusting.
- **`HIDDEN shows X of Y`** with X < Y: some hidden items aren't listed in the sidebar (often DLC grouped under a game) and won't be processed.
- **Steam gets sluggish after many hours:** restart Steam with debugging enabled (setup steps 1–2), go back to Hidden Games, and run the script again.
- **Nothing on `localhost:8080`:** your Steam version doesn't accept the debug switch you used. Try the other one from setup step 2.
