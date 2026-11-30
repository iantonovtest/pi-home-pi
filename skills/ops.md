# Operations: service, editing code, git

## Restarting the Flask app
- `ssh ivo@192.168.100.18 'sudo -n systemctl restart home-control'` (ivo has passwordless sudo for systemctl).
- Port may take ~15 s (first device-poll cycle is slow) - verify: `systemctl status home-control` + `curl -s -o /dev/null -w '%{http_code}' localhost:8080/api/devices` -> 200.
- NEVER start app.py manually; always go through the service.
- If a manual kill is ever truly needed, use the bracket pattern `pkill -f "[p]ython app.py"` (the plain pattern self-matches the ssh session and kills it).

## Editing code
1. Write the patch script locally (write_file) - never an ssh heredoc (quoting breaks, half-applied patches).
2. `scp script.py ivo@192.168.100.18:/tmp/script.py`
3. `ssh ivo@192.168.100.18 'cd ~/pi-home && ./venv/bin/python /tmp/script.py'`
4. The script must assert anchors exist BEFORE writing; on a miss print diagnostics (line numbers + `repr()` of candidate lines) and exit without writing.
5. Verify: `./venv/bin/python -m py_compile <file>` passes, then service restart + API 200 check.
- If an anchor miss contradicts interactive `grep -n` confirmation: do NOT retype the string and retry. Rewrite with line-index matching (find lines by content, splice by index) + diagnostics. Blind string-retry failed twice in a row on byte-identical content; the line-index version succeeded.
- Keep a `.bak-<yyyymmdd>` copy of any file before patching (git-ignored).

## Git
- Remote: `git@github.com:iantonovtest/pi-home-pi.git` (private, branch `main`) - push with plain `git push` from the Pi (deploy key `~/.ssh/id_ed25519_github` wired via `~/.ssh/config`). Identity: `ivo <ivo@localhost>`.
- `.gitignore` must cover: `config.json` (real tokens), `home.db*`, `venv/`, `__pycache__/`, `*.bak-*`, `vacuum_map/`, `*.log`.
- SECRET PITFALL: docstring examples in `devices/*.py` carry REAL device tokens and a TV PSK in their "Config fields" blocks. After touching any docstring (and before committing), grep the tree for 32-char hex token literals and `"psk"` values, redact to placeholders, re-scan. Never put a PAT in the remote URL.
- Update `skills/` files when knowledge changes; commit + push like any other change.
