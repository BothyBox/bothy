# RUNBOOK - cutover: this box from the checkout (`just`) to the installed `bothy` (`full`)

> **The owner runs this, and approves it before the window.** Nothing here is run by an
> agent against the live box. Every step has a check, the expected output, and the way back.
> Rehearsed end to end on a lab VM shaped like this box with the published release **v0.5.0**, from
> this text, on 2026-12-10 (#541): move the checkout, migrate, every check in section 5, `--back`,
> migrate again. Evidence: [`docs/plans/thin-bothy/spike-results.md`](../plans/thin-bothy/spike-results.md),
> section "Cutover rehearsal with v0.5.0" (the earlier rehearsals with v0.4.0 and v0.4.1 are above it
> there). Plan: #544. This runbook: #542.
>
> **Release: v0.5.0.** `scripts/install.sh` on `main` pins it (#624). `bothy` runs no `sudo`: the
> `sudo` lines it prints are run by hand (4.1, 4.3, section 6).

**What changes:**
- The checkout moves to `~/projects/BothyBox/bothy`, and `~/stacks` stays as a symlink to it (section 2.5).
- The stack runs from `~/.local/share/bothy` (the install root), with config and secrets in `~/.config/bothy`.
- It is updated from GitHub releases (`bothy update`, Settings > Updates).
- The host units come from the release's host asset.
- The checkout stops serving: its containers are stopped, those of its `bothy` project are removed (containers only), and its units are disabled.

**What does not change:**
- The data. Postgres (with Keycloak's realm and users), Grafana, VictoriaMetrics, Loki and Alloy are **adopted by volume name**: nothing is copied.
- `.env`'s secrets (imported verbatim; checked by sha256).
- The addresses: `:80`, `:3000`, `:8090`, `:8100` and `:8110`, and Postgres on `127.0.0.1:5432`.
- Grafana's alert e-mail (`GF_SMTP_*`, `ALERT_EMAIL_TO`), the OCI data sources, Settings > Users, Credentials, Backups and Audit.
- Files' folders: `home` and `projects` read-only, `stacks` and `notes` editable (Settings > Folders). `stacks` is editable only after the move (2.5).
- The notes in `~/claude-notes`, and the host logs in `~/.local/state/devbox-logs`: bound in place.
- The minikube cluster `thales-scc`.

**What the box loses** (dry-run sections "ports" and "not migrated / unsupported"):
- Published ports `8428`, `3100`, `9100` and `8082`; the dry run's `ports` section names each one's users.
- Renaming a project from the portal (it needs the container list).

**Downtime to expect** (rehearsal, 4 vCPU / 8 GiB guest, images already pulled):

| Step | Whole step | Portal `:80` | Grafana | Keycloak (sign-in) |
|---|---|---|---|---|
| migrate | 74-104 s | 16-17 s down, flapping for up to ~80 s | 26 s | 51-82 s |
| `--back` | 82-91 s | 26-32 s, flapping up to ~110 s | 25-35 s | 53-60 s |
| a failed migrate (auto-restore) | 102-172 s | 24-27 s, flapping up to ~160 s | 26 s | 57-71 s |
| **v0.4.1, final rehearsal:** migrate | 119-136 s | 21-24 s, flapping up to ~71 s | 33-41 s | 64-67 s |
| **v0.4.1, final rehearsal:** `--back` | 88 s | 23 s | 22 s | 59 s |
| **v0.5.0 rehearsal:** migrate (first, then again) | 135 s, 186 s | 24-30 s, flapping up to ~124 s | 37-46 s | 65-85 s |
| **v0.5.0 rehearsal:** `--back` | 78 s | 33 s, flapping up to ~98 s | 31 s | 68 s |

The first three rows are v0.4.0 (#541's first rehearsal), then v0.4.1, then v0.5.0.

The release's own images (4) are pulled **before** anything stops, so a slow network lengthens the run but not the outage.

---

## 0. Decide before the window (owner)

1. **The release: v0.5.0.**
2. **The cluster namespaces.** The checkout's catalog names `thales-dev` and `thales-pre-prod`, but **`thales-dev` does not exist** in `thales-scc` today. migrate asks the cluster (`kubectl --context thales-scc get namespaces`, read only) and carries only `thales-pre-prod`, with a warning naming `thales-dev` (decision 1 on #542). No flag is needed; `--cluster-namespaces` still wins if given.
3. **What relied on the closed ports:** `8428` (anything querying VictoriaMetrics directly; Grafana and the portal still do), `3100`, `9100` and `8082`. Accept the loss, or plan a replacement.
4. **Move the checkout before migrate** (recommended, 2.5), not after the soak. Only one folder can be editable (`~/projects`), so with the checkout at `~/stacks` the installed Files serves `stacks` **read-only** and the config forms are gone. Moving it later does not fix that by itself, and `--back` compares the recorded checkout path.

## 1. Preflight (the day before, and again right before the window)

Run each check; a line that does not match stops the cutover. **Reading this file raw** (a
terminal, an editor): a `\|` inside a table is Markdown's escape for `|`, so type `|`. The
rendered page shows `|` already. Regex alternation is written with `-e` here, so a missed
escape cannot turn a check silently empty. The commands below use
`BOX_IP=$(grep '^BOX_IP=' ~/stacks/.env | cut -d= -f2-)`.

| # | Check | Command | Expected |
|---|---|---|---|
| 1.1 | Checkout clean, on main | `git -C ~/stacks status --porcelain; git -C ~/stacks rev-parse --abbrev-ref HEAD` | nothing; `main`. **A dirty pin line is a deliberate rollback marker (README rule 13): read it before anything.** migrate refuses a dirty checkout; `--allow-dirty` only after you have read the diff. |
| 1.2 | No updater job pending | `ls ~/.local/state/bothy/updates/spool/; just update-status` | empty spool; no running job |
| 1.3 | Backup fresh and off-box | `just backup` then `ls ~/backups/postgres ~/backups/state | tail -3` and the mirror (`$BOTHY_BACKUP_MIRROR`) | today's files in both places. migrate re-uses a backup younger than 2 h and otherwise runs `just backup` itself. |
| 1.4 | Memory and disk | `free -m; df -h ~` | `available` well above 6.2 GB once the checkout stops (the gate is 6304 MiB for `full` plus the OCI and cluster modules; the cluster's memory counts as used); several GB free for 4 images |
| 1.5 | minikube up | `minikube -p thales-scc status; kubectl --context thales-scc get ns` | Running; `thales-pre-prod` listed (and know whether `thales-dev` is, see 0.2) |
| 1.6 | Keycloak's master admin password still equals `DEV_LOGIN_PASSWORD` (#590) | the dry run (step 3) | its Keycloak line says `the master admin "admin" signs in with DEV_LOGIN_PASSWORD ... (checked read only)`. A drift is a refusal that prints the `kcadm set-password` fix; before v0.4.1 it failed the install's `keycloak-init` after the stop (172 s, auto-restored). |
| 1.7 | The kubelet token is readable by you (#592) | the dry run (step 3) | no `cannot read ... monitoring/kube-auth/token` refusal. **Today it is `nobody 600`**, so the first dry run refuses and prints the fix: `sudo chown "$USER" ~/stacks/monitoring/kube-auth/token` (VictoriaMetrics runs as root and still reads it). |
| 1.8 | The units' tools resolve outside mise shims | `command -v minikube kubectl helm docker python3` in the shell you will run `bothy` from | absolute paths under `~/.local/share/mise/installs/...` or `/usr/...`, **not** `.../mise/shims/...`. `bothy host install` copies this shell's PATH into the units; `bothy-minikube` and `bothy-cluster-auth` run `minikube`, `kubectl` and `helm` from it. On this box all three live under mise. |
| 1.9 | Nothing else depends on the checkout path | `rg -l --hidden -g '!.git' -e "$HOME/stacks" -e '~/stacks' ~/projects ~/claude-notes ~/.config/systemd/user /etc/systemd/system` | only the checkout's own units (listed in step 3, `wsl-fix-mtu.service` included: its `Documentation=` names the checkout) and notes text; the `thales-*-forward` user units mention `minikube-stacks`, not this checkout. Also the Windows tasks (`DevBox-*`): none points into the WSL checkout. |
| 1.10 | Baselines to compare against | `curl -s http://127.0.0.1/ \| wc -c`; open Settings > Users | note the portal's byte count. Settings > Users answers **502 today**, migrate or not: Keycloak 26.8 accepts an admin-API token only with the `kc-admin-api` scope, which the `bothy-admin` client lacked (found in the lab: 502 on a fresh checkout before any migrate; the live box's Traefik log shows the same 502 on 2026-12-03). Fix once, on the checkout: `git pull` (the fixed `scripts/keycloak-admin-client.sh`), then `just admin-client`. Then it answers 200, and still did after `migrate` and `--back` in the lab. |
| 1.11 | No unhealthy container | `docker ps --filter health=unhealthy` | nothing. **On 2026-12-10 `traefik` was unhealthy here:** its container still had the 128m limit, `main` says 256m. `cd ~/stacks && just up-edge` recreates it (a few seconds without `:80`). `--back`, and the restore after a failed migrate, start the existing containers and require each one with a healthcheck to be healthy. |

## 2. Install the binary

```sh
cd ~/stacks
git pull --ff-only          # main pins v0.5.0 in scripts/install.sh (#624)
sh scripts/install.sh --dry-run
sh scripts/install.sh
bothy version
```

- `install.sh` installs the release main pins, checked against the pinned checksum. `sh scripts/install.sh --dry-run` must say `version v0.5.0`; an older version means the pull did not happen.
- **Expected:**
  - `checksums.txt matches the pin`
  - `... matches checksums.txt`
  - `build provenance verified (gh attestation verify)`. gh is logged in on this box. A logged-out gh is refused; #593 makes the message say so.
  - `bothy 0.5.0 (commit 99310c301608, ...)`
- It writes only `~/.local/bin/bothy`, and starts nothing. **Way back:** `rm ~/.local/bin/bothy`.

## 2.5. Move the checkout, leaving a symlink

The stack keeps running: containers hold their bind mounts by inode, and every path under `~/stacks`
still resolves. In the rehearsal 22 containers stayed up and healthy, the portal answered the same
bytes, a restarted container came back, `just` and the collector worked from the old path.

```sh
mkdir -p ~/projects/BothyBox
test ! -e ~/projects/BothyBox/bothy && mv -T ~/stacks ~/projects/BothyBox/bothy && ln -s ~/projects/BothyBox/bothy ~/stacks
```

| Check | Expected |
|---|---|
| `ls -ld ~/stacks` | a symlink to `~/projects/BothyBox/bothy` |
| `git -C ~/stacks worktree list` and `git -C <a worktree> status` | the worktrees still work (their `.git` files name `~/stacks`, which resolves) |
| `docker ps --filter health=unhealthy; curl -s http://127.0.0.1/ \| wc -c` | nothing; the byte count from 1.10 |

**Keep the symlink until section 8.** The checkout's system units and most of its containers' bind
mounts name `~/stacks`: without it `--back` starts containers on paths that do not exist.
`--from ~/stacks` and `--from ~/projects/BothyBox/bothy` are the same checkout to `bothy`.

**Way back:** `rm ~/stacks && mv -T ~/projects/BothyBox/bothy ~/stacks` (`rm` on the symlink removes
only the link). Do this only on a checkout-run box, never while migrated.

Claude Code keys a project's memory by its resolved path, so a session started in the checkout after
the move may not see the memory saved for `~/stacks` until that folder under `~/.claude/projects/`
is carried over.

## 3. Dry run, and read it

```sh
bothy migrate --from ~/stacks --dry-run --host | tee ~/migrate-dry-run.txt
```

It changes nothing, and it exits 64 while it has refusals. Read every section, against these expected values:

- **checkout:** the first line names `the checkout at .../projects/BothyBox/bothy` (resolved); `git clean`, `updater no job pending`. Backups older than 2 h read `not fresh: the real run takes one first`.
- **running compose projects:** edge, postgres, auth, monitoring, bothy, headlamp. Project `bothy`'s 7 containers are marked REMOVED (containers only).
- **cluster overlay:** carried, network `thales-scc`, node `192.168.49.2`.
- **volumes:** `adopt` for 5 (`monitoring_{alloy,grafana,loki,victoriametrics}_data`, `postgres_postgres_data`); `monitoring_promtail_positions` and `monitoring_prometheus_data` are kept unused.
- **secrets:** `import` for 11 names: 9 from `.env` (`GF_SMTP_PASSWORD` among them), plus `OCI_K8S_CA` and `OCI_K8S_TOKEN` from `monitoring/oci-auth.env`.
- **inputs:** `ALERT_EMAIL_TO`, `BOX_IP`, `DEV_LOGIN_USER`, `GF_SMTP_*`, `GRAFANA_ADMIN_EMAIL`, `GRAFANA_USER` and `OCI_NODE` from `.env`; `FILES_DIR` (`HOME_ROOT`), `FILES_EDIT_DIR` (`PROJECTS_ROOT`), `HOST_LOGS_DIR`, `NOTES_DIR` and the `KUBE_*` values. Under **warnings**, a line naming `thales-dev` as not carried.
- **.env keys left in the checkout:** `OAUTH2_CLIENT_ID`/`_SECRET`, `POSTGRES_DB`, `POSTGRES_USER`, `WIKI_DB_PASSWORD`. `POSTGRES_DB` and `POSTGRES_USER` are the defaults on this box, which `full` uses too.
- **Files folders:** `home` read-only, `projects` read-only and scanned, **`stacks` `~/projects/BothyBox/bothy`, editable**, `notes`. A `stacks` that reads `read-only` means 2.5 was not done.
- **Grafana:** every line `carried`.
- **not migrated / unsupported:** the config-forms note (renaming a project), `carried (settings-admin)`, `carried (oci-sources)`, ports `3100, 8082, 8428, 9100`.
- **then:** `bothy install --mode full plus oci-sources,cluster --import-env .../.env (bind 0.0.0.0), and the host layer (--host)`.
- **the host layer (--host):** `core`; `group updater`; `group cluster for minikube.service, profile thales-scc`; `group windows-host for wsl-fix-mtu.service`; `backup mirror <path> (from the checkout's .env)`.
- **Keycloak:** `the master admin "admin" signs in with DEV_LOGIN_PASSWORD ... (checked read only)` (1.6).
- **live state:** each `copy` row with its size; `bind notes` points at `~/claude-notes`, `bind host logs` at `~/.local/state/devbox-logs`. A `cannot read` refusal is 1.7.
- **host units:** the user `bothy-collector.*` and the system units `stacks-backup.*`, `bothy-inventory.*`, `bothy-updater*`, `bothy-updates-discover.*`, `minikube.service` and `wsl-fix-mtu.service`.
- **refused:** on this box the first dry run refuses for **the kubelet token** (1.7) and for **`bothy-updater.path` and `bothy-updater-auto.timer`** being enabled; it prints `before the real run (bothy does not run sudo): sudo systemctl disable --now ...`.

On 2026-12-10 the real box's dry run (v0.5.0, before the move) showed exactly this, with those three
refusals, `stacks` read-only, and nothing else lost.

## 4. The window

### 4.1 What the dry run refused: the token's owner, and the checkout's system timers (the exact list it printed)

```sh
sudo chown "$USER" ~/stacks/monitoring/kube-auth/token
sudo systemctl disable --now bothy-inventory.timer bothy-updater-auto.timer bothy-updater.path bothy-updates-discover.timer stacks-backup.timer
bothy migrate --from ~/stacks --dry-run --host | tail -3
```

Expected: `dry run: nothing was changed` and no `refused` section. Leave `minikube.service` and `wsl-fix-mtu.service` enabled until 4.3.

### 4.2 Migrate

```sh
bothy migrate --from ~/stacks --host 2>&1 | tee ~/migrate-$(date +%F).log
```

The steps, in order:
1. the release is verified, its attestation included (gh is logged in here; a release that cannot be attested is refused before anything stops, unless `--skip-attestation`), and its images are pulled;
2. `backup: a fresh one exists` (or a `just backup`);
3. `stopping the checkout` (19 containers);
4. `copying live state`: `wrote 3 Files folder(s)`, then each row `ok`;
5. `bothy install --mode full ...`, with `up` taking about 1-1.5 min;
6. the verify lines;
7. the host layer: `core`, `updater`, `cluster` (profile `thales-scc`) and `windows-host`, the backup mirror in `host.env`, and `enabled and started ... bothy-cluster-auth.timer`; then the printed `sudo` lines (4.3);
8. `verifying the migration`: the realm, 5 volumes `mounted by bothy-*`, `secrets 11 imported, each equal ...`, the issuer `http://$BOX_IP:8090/realms/devbox`.

The last lines read `migrated: this box now runs the installed full release 0.5.0`.

**If it fails,** it restores the checkout by itself and says so: `the checkout-run box was restored and verified (nothing was deleted)`. Read the `FAILED at ...` line, then re-enable the timers (4.1, `enable --now`) and stop for the day. Do not retry on the spot.

### 4.3 The two system units that are root's

Run the five `sudo` lines migrate printed, from the same shell as 1.8 (two `install` lines for the
units, one for `/usr/local/sbin/wsl-fix-mtu`, `daemon-reload`, `enable --now`). They do not disable the
checkout's two units, so do that as well:

```sh
sudo systemctl disable minikube.service wsl-fix-mtu.service
grep -E '^(Environment=PATH|ExecStart)' /etc/systemd/system/bothy-minikube.service ~/.config/systemd/user/bothy-cluster-auth.service
journalctl --user -u bothy-cluster-auth.service -n 40 | rg 'Alloy|skipped|done'
```

Expected:
- `bothy-minikube` and `bothy-wsl-fix-mtu` enabled and active, and `kubectl --context thales-scc get nodes` Ready (a no-op start takes about a minute);
- the PATH line holds the mise install directories from 1.8;
- `cluster-auth: done`. `done, except the pod-log reload (pending; retried on the next run)` means Docker could not be asked (#591): fix the cause, run `systemctl --user start bothy-cluster-auth.service` and read the journal again. (In the lab the guest's user manager predated the user joining `docker`; on this box it holds the group.)

## 5. Verify (each by bytes, not by a 200: README rule 7)

| # | What | Command or action | Expected |
|---|---|---|---|
| 5.1 | the layout | `bothy --json update --check \| jq '{kind,current,latest}'` | `kind: installed`, `current: 0.5.0` |
| 5.2 | host layer | `bothy host status; echo $?`, **in the shell migrate ran from** | groups core, cluster, updater, windows-host; every unit `file ok`; `backup mirror: <path>`; exit 0. A shell with a different `PATH` reports the units that carry a PATH as `file STALE` and exits 1: that is the comparison, not a fault |
| 5.3 | containers | `docker ps --filter health=unhealthy; docker ps --format '{{.Names}}' \| rg -c '^bothy-'` | none unhealthy; the `bothy-*-1` set plus `thales-scc`, `bothy-sonarqube` and the MCP container |
| 5.4 | ports | `for p in 80 3000 8090 8110 8100; do curl -s -o /dev/null -w "$p %{http_code} %{size_download}\n" http://$BOX_IP:$p/; done` | `80 200 <the byte count from 1.10>`, `3000 302`, `8090 302`, `8110 302`, `8100 404` (it serves file bytes only); and `8428 3100 9100 8082` answer nothing (closed, as the dry run said); `ss -Hltn 'sport = :5432'` shows `127.0.0.1:5432` only |
| 5.5 | sign-in | a browser at `http://$BOX_IP/` | Keycloak login, then the Control page |
| 5.6 | data | Grafana: folders and dashboards as before; Explore on Prometheus shows `up`; postgres through the stack (`docker exec bothy-postgres-1 psql -U <user> -l`; also from the host, `psql -h 127.0.0.1`) | same folders, the same databases |
| 5.6a | admin pages | Settings > Users & roles, Credentials, Backups, Audit as a user holding `operator`; then as one without it | the four pages fill (Credentials and Backups after the first `bothy-inventory` run); without `admin`, each request is refused (403) |
| 5.6b | OCI | Grafana > Connections > Data sources > OCI Prometheus > Save & test | `Successfully queried the Prometheus API` |
| 5.7 | notes editing | Files: open a note, Edit (as a user holding `editor`), save | the file changed in `~/claude-notes` (`git -C ~/claude-notes status`); Files lists `home`, `projects`, `stacks`, `notes` |
| 5.8 | ConfigMap | Cluster > Config in `thales-pre-prod`: change one key and change it back | `kubectl --context thales-scc -n thales-pre-prod get cm thales -o jsonpath='{.data.<KEY>}'` follows |
| 5.9 | pod logs | Grafana Explore, Loki: `{namespace="thales-pre-prod", job="kubernetes-pods"}` | lines from the last minute, labels `cluster="thales-scc"`, `k8s_container` |
| 5.10 | metrics | Explore, Prometheus: `up{job=~"kube.*"}` | `kube-state-metrics`, `kubelet` and `kubelet-cadvisor` at 1 |
| 5.11 | Headlamp | `http://$BOX_IP:8110` | login, then cluster `thales-scc` with its namespaces |
| 5.12 | updater page | Settings > Updates | layout `installed` (after the first `bothy-updates-discover` run; `systemctl --user start bothy-updates-discover.service` to not wait) |
| 5.13 | backup | `systemctl --user start bothy-backup.service; journalctl --user -u bothy-backup.service -n 40 \| rg -e notes -e mirror -e done` | `stack/bothy-files/notes is read from ~/claude-notes`, a `mirror:` line, `done`; and `tar -tzf "$(fd -t f 'state-' ~/backups/state \| sort \| tail -1)" \| rg -c 'stack/bothy-files/notes/'` above 0 |
| 5.14 | nothing runs from the checkout | `rg -l "$HOME/stacks" ~/.config/systemd/user /etc/systemd/system` and `systemctl is-enabled` on each | only checkout units that are **disabled** (`minikube.service` too, after 4.3), or `static` (the `.service` units, which only those disabled timers and paths start) |
| 5.15 | folders | Settings > Folders, as `admin` | `home` read-only, `projects` read-only and scanned, `stacks` `~/projects/BothyBox/bothy` editable; the text names the `notes` folder as always there. The list is locked until unlocked |
| 5.16 | secrets stay closed | Files, as `operator`: open `stacks/.env`, then `projects/BothyBox/bothy/.env` | both refused |
| 5.17 | alert e-mail (**sends a real mail**) | `docker stop bothy-postgres-exporter-1`, wait for the mail (about 4 min), then `docker start bothy-postgres-exporter-1` | `[FIRING:1] Instance down` arrives at `ALERT_EMAIL_TO`, later `[RESOLVED]` |
| 5.18 | portal | Overview, signed in | the service counts and groups, box vitals with graphs. The checkout's stopped containers show as `off` until section 8 |
| 5.19 | edge | `docker inspect bothy-traefik-1 --format '{{.State.Health.Status}} {{.HostConfig.Memory}}'`; Prometheus `up{job="traefik"}` | `healthy 268435456`; 1 |
| 5.20 | host logs | Grafana Explore, Loki: `{job="host-processes"}` | lines, if a host process wrote one in the range |

## 6. Rollback (until step 8)

```sh
bothy migrate --back --from ~/stacks
sudo systemctl enable --now bothy-inventory.timer bothy-updater-auto.timer bothy-updater.path bothy-updates-discover.timer stacks-backup.timer
sudo systemctl disable bothy-minikube.service bothy-wsl-fix-mtu.service && sudo systemctl enable minikube.service wsl-fix-mtu.service   # only if 4.3 swapped them
```

`--back` prints only the first `sudo` line (the timers); the third is not in its output.
`~/stacks` must still be the symlink of 2.5.

**What `--back` does** (78-91 s in the rehearsals):
- `docker compose down` of the installed stack. No volume is removed, and the install root and secrets are kept.
- It removes the host layer's user units and puts the checkout's collector unit back.
- It puts the receipt aside.
- It starts the checkout's containers, recreating the 6 of project `bothy` with `just up-apps` (no build, the images they ran).
- It undoes the realm changes.
- It verifies that the portal answers **the same bytes as before**.

Its last lines print the `sudo systemctl enable --now` above.

**After it:** run `just doctor`, then the 1.10 baselines (in the lab, Settings > Users answered 200 after `--back`). A later `bothy migrate` resumes, and keeps the host groups recorded in `<root>/host/host.json`; repeat 4.1 and 4.3 around it (rehearsed).

## 7. Soak

Run like this for a week. Then do one `bothy update` from a real release, from Settings > Updates or a shell, before step 8 (#542 step 4).

## 8. Retire the checkout, and make it a dev checkout

Only after the soak, and in this order. The checkout is already at `~/projects/BothyBox/bothy` (2.5).
**From here, rolling back means recreating the `~/stacks` symlink and the units first.**

1. **Remove the checkout's system units** (they are disabled since 4.1 and 4.3):

   ```sh
   sudo rm /etc/systemd/system/{stacks-backup.service,stacks-backup.timer,bothy-inventory.service,bothy-inventory.timer,bothy-updater.path,bothy-updater.service,bothy-updater-auto.service,bothy-updater-auto.timer,bothy-updates-discover.service,bothy-updates-discover.timer,minikube.service,wsl-fix-mtu.service}
   sudo systemctl daemon-reload
   rm -r ~/.local/lib/bothy-updater
   ```

   `~/.local/lib/bothy-updater` is the checkout updater's own copy, and nothing runs it now. The checkout's user collector unit was already moved into `<root>/migration/units` by migrate. **Keep `/usr/local/sbin/wsl-fix-mtu`**: `bothy-wsl-fix-mtu.service` runs it.
2. **Check that nothing holds the old path:** `lsof +D ~/projects/BothyBox/bothy` shows nothing, or an editor.
3. **Remove the symlink and repair the worktrees.** Worktrees made before the move name `~/stacks/.git`:

   ```sh
   rm ~/stacks
   git -C ~/projects/BothyBox/bothy worktree repair ~/stacks-wt/*
   ```

4. **What must change, and what need not:**
   - **Files folders:** nothing. `stacks` already names the new path (Settings > Folders), and its `.env` and secrets are refused there and under `projects` (#540).
   - **The collector:** it reads `PROJECTS_ROOT` (`~/projects`), so the dev checkout shows up as a project in the portal. That is expected; it is listed once, by its real path (#540).
   - **The notes path:** `NOTES_DIR` stays `~/claude-notes`. It is independent of the checkout, so nothing moves.
   - **The notes text:**
     - `~/claude-notes`: README rules 13, `stack/*` and `machine/claude-code.md`;
     - the memory note "live checkout stays on main" (now historical);
     - `~/.claude/CLAUDE.md` ("the shared dev stack under `~/stacks`");
     - this KB.

     Each still says `~/stacks` and the `just` workflow (#542 step 6).
   - **User units:** none of ours point at the checkout after migrate. The `thales-*-forward` units are Tals', and unrelated.
5. **Never run the dev checkout's stack on this box.** Its project name is `bothy`, the same as the installed stack's, and it publishes the same ports: `just up` in `~/projects/BothyBox/bothy` would collide with the live box. Develop and test in a lab VM (`lab/lab.sh`) or in CI.
6. **Checks (#542 acceptance):**
   - `bothy update --check --json` reports `kind: installed`;
   - `lsof +D ~/projects/BothyBox/bothy` shows only editors;
   - `rg -l "$HOME/stacks|~/stacks" /etc/systemd ~/.config/systemd` is empty (#544).

## 9. Known issues found in the rehearsal

| Issue | Effect on this box with v0.4.0 | With v0.4.1 |
|---|---|---|
| #592 the kubelet token is `nobody 600` and unreadable | the migrate fails and restores (about 24 s outage) | a dry-run refusal with the `chown` (1.7, 4.1) |
| #590 Keycloak admin password drift is not checked by the dry run | the migrate fails after the stop and restores (about 170 s) | a dry-run refusal (1.6); an `up` failure names the service and its last log lines |
| #587 `--host` installs only `core` | no pod logs, Settings > Updates says `checkout`, the inventory stops | migrate installs `updater` and `cluster` |
| #588 `BOTHY_BACKUP_MIRROR` is not carried | no second backup copy | carried into `host.env`; `bothy host status` warns when there is none |
| #589 the dry run does not list the lost admin pages, OCI data sources and closed ports' users | surprises after the window | the dry run lists each, and v0.4.1 carries the admin pages, loopback Postgres and the OCI data sources (#596) |
| #591 cluster-auth's Alloy reload; a repeated `--with` | pod logs silently off; a host group silently missing | the reload is retried; `--with` repeats are merged, other repeated flags refused |
| #593 `install.sh` with a logged-out gh | a misleading refusal | names the logged-out gh; `bothy install` now refuses too, unless `--skip-attestation` |
| #594 the dry run says Files is read-only in `full` | wrong text only | fixed |
| the units' PATH is captured from the shell | `bothy-minikube` / `cluster-auth` cannot find mise's minikube, kubectl and helm | 1.8 (unchanged) |
| the units' PATH is compared with the shell's (v0.5.0) | - | `bothy host status` says `STALE` from a shell with another PATH (5.2) |
| `--back` prints no line for the root units of 4.3 (v0.5.0) | - | section 6 has the line |
| `thales-dev` is missing from the cluster | cluster-auth skips bothy-ops' account | migrate carries only `thales-pre-prod`, with a warning (0.2) |
| Settings > Users 502 (Keycloak 401) | the page is down, migrate or not | not migrate: Keycloak 26.8's `kc-admin-api` scope; `just admin-client` with the fixed script (1.10) |
