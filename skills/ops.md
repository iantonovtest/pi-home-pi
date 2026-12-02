# Operations: service, editing code, git

## Restarting the Flask app
- `ssh ivo@192.168.100.18 'sudo -n systemctl restart home-control'` (ivo has passwordless sudo for systemctl).
- Port may take ~15 s (first device-poll cycle is slow) - verify: `systemctl status home-control` + `curl -s -o /dev/null -w '%{http_code}' localhost:8080/api/devices` -> 200.
- NEVER start app.py manually; always go through the service.
- If a manual kill is ever truly needed, use the bracket pattern `pkill -f "[p]ython app.py"` (the plain pattern self-matches the ssh session and kills it).

## Editing code (local git workflow, since 2026-12-01)
Local checkout: `C:\Users\ivoan\pi-home` on the PC, remote `origin` = GitHub (`git@github.com:iantonovtest/pi-home-pi.git`; PC ssh key `~/.ssh/id_ed25519`, comment `hermes@desktop-ivo`). Work happens on branch `develop`; `main` is the release branch - what the Pi runs and what GitHub holds. The PC pushes to GitHub; the Pi only PULLS from GitHub (it never pushes).
1. Edit files in the local checkout on `develop` (normal file edits; review with `git diff`).
2. `git add` + `git commit` (identity `ivo <ivo@localhost>` is set in the checkout).
3. Push to GitHub: `git push origin develop`
4. Test on the device: `ssh ivo@192.168.100.18 'cd ~/pi-home && git fetch origin && git checkout -B develop origin/develop && sudo -n systemctl restart home-control'` -> wait ~15 s -> API 200 check. Docs/skills-only commits need no restart. (`-B origin/develop` force-resets the Pi's local test branch to upstream - it is disposable.)
5. Once tested, deploy: on PC `git checkout main && git merge develop && git push origin main`, then on the Pi `git fetch origin && git checkout -B main origin/main` (+ restart if code changed).
6. Test fails: fix on `develop`, push, retest. `main` must never contain untested code.
- Rollback: on the Pi `git fetch origin && git checkout -B main origin/main` (last release) + restart.
- Both checkouts (PC and Pi) point `origin` at GitHub; the Pi's stale local `develop` branch is why checkouts use `-B origin/<branch>`.

## Git
- Both remotes point at `git@github.com:iantonovtest/pi-home-pi.git` (private, branch `main`): PC `origin` and Pi `origin`. The PC pushes (ssh key `~/.ssh/id_ed25519`); the Pi only pulls (deploy key `~/.ssh/id_ed25519_github` wired via `~/.ssh/config`). Identity: `ivo <ivo@localhost>`.
- `.gitignore` must cover: `config.json` (real tokens), `home.db*`, `venv/`, `__pycache__/`, `*.bak-*`, `vacuum_map/`, `*.log`.
- SECRET PITFALL: docstring examples in `devices/*.py` carry REAL device tokens and a TV PSK in their "Config fields" blocks. After touching any docstring (and before committing), grep the tree for 32-char hex token literals and `"psk"` values, redact to placeholders, re-scan. Never put a PAT in the remote URL.
- Update `skills/` files when knowledge changes; commit + push like any other change.
