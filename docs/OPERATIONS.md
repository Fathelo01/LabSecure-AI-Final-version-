# LabSecure AI — Operations Runbook

Written for whoever installs and runs a deployment. Read the installation
preconditions before the first install; they are not optional.

---

## Installation preconditions

### 1. Mechanical override on every controlled door — REQUIRED

**Every door under LabSecure control must have a mechanical key override or
mechanical egress that operates with the system completely powered off.**

This is normally a fire-code requirement already — egress must not depend on
powered systems. It is also what makes the software's failure mode acceptable:

- LabSecure **fails secure**. Doors default to locked on restart, and access is
  denied when the emergency state cannot be read, when a schedule is
  unparseable, or when a liveness check fails.
- Fail-secure is correct for a security product, but it means an outage is a
  **lockout**, not an opening.
- The mechanical override converts a lockout from "people are trapped" into
  "someone uses a key."

Do not install without it. Record it on the installation checklist and have the
customer sign it.

### 2. Master key handover — REQUIRED

> **If `LABSECURE_MASTER_KEY` is not set, the software generates a new key and
> carries on.** That is correct on a first run and silently destructive on any
> later one: existing templates become undecryptable and nothing visibly breaks
> until someone's face stops opening a door. Startup now checks the key against
> stored records and logs `MASTER KEY MISMATCH` when they disagree — but the
> only real protection is setting the variable explicitly.

The master key decrypts every biometric template **and every backup**. There is
no recovery path. If it is lost, all enrolled people must re-enroll.

At installation:

1. Generate the key:
   ```bash
   python -m backend.cli genkey
   ```
2. Set it as `LABSECURE_MASTER_KEY` in the deployment's `.env`.
3. Print it, seal it in an envelope, and place it in the customer's safe.
4. Record it in the customer's password manager as a second copy.
5. **Have the customer sign that they received and stored it.**

Store the key **separately from the backups**. A backup archive plus its key in
the same location is a single point of both failure and compromise.

For larger sites, consider Shamir secret sharing (3-of-5) so no single person can
lose or remove it.

### 3. Deployment isolation

Each customer runs an isolated deployment with its own SQLite database and its
own master key. There is no cloud datastore: biometric data never leaves the
customer's premises and never reaches the vendor.

Back up `backend/db/` — it holds the database and enrollment photographs.

Set `LABSECURE_SITE_NAME` and `LABSECURE_DEPLOYMENT_ID` so logs and metrics
identify the site.

---

## Backup and restore

### Taking a backup

```bash
python -m backend.cli backup /var/backups/labsecure-$(date +%F).lsb --verify
```

`--verify` runs the restore drill immediately. Use it.

The archive is encrypted with the master key. Its manifest — document counts and
timestamps, never contents — stays readable without the key so you can inspect
an archive before restoring it.

### Verifying an existing archive

```bash
python -m backend.cli verify /var/backups/labsecure-2026-08-28.lsb
```

This decrypts the archive, restores it into a throwaway database, and then
decrypts a real biometric template out of that restored copy. Only a **PASS**
means the archive plus the key you hold can actually rebuild the system.

**An untested backup is not a backup.** For encrypted biometric data, an archive
you cannot decrypt is indistinguishable from no archive at all.

### Restoring

```bash
python -m backend.cli restore /var/backups/labsecure-2026-08-28.lsb --yes
```

Restore merges by document id: it overwrites matching records and leaves
anything not in the archive untouched. It is deliberately not a destructive
wipe-and-replace, so a partial archive cannot destroy a working system.

Restore only specific collections with `--collections users schedules`.

### Recommended schedule

| | |
|---|---|
| Frequency | Nightly, automated |
| Retention | 30 days |
| Offsite | At least one copy, key stored elsewhere |
| Drill | `verify` on every backup; full restore to a spare machine quarterly |

Door state is deliberately **not** backed up. It is ephemeral and rebuilt from
schedules on startup; restoring a stale unlock would be a security regression.

---

## Key rotation

Run this if the master key may have been exposed.

```bash
# 1. Back up first, and verify it.
python -m backend.cli backup /var/backups/pre-rotation.lsb --verify

# 2. Generate the replacement.
python -m backend.cli genkey

# 3. Preview.
python -m backend.cli rotate-key --new-key <NEW_KEY> --dry-run

# 4. Rotate.
python -m backend.cli rotate-key --new-key <NEW_KEY> --yes
```

Then set `LABSECURE_MASTER_KEY` to the new key and restart.

**Keep the old key** until you have taken a fresh backup and verified it. Records
that fail to re-encrypt are left readable under the old key and reported by name,
so a partial rotation is recoverable — but only if you still have that key.

Rotation covers biometric templates and administrator TOTP secrets. Old backup
archives remain encrypted under the **old** key; keep it as long as you keep them.

---

## Door controllers

Each controller gets its **own** key, so one lost unit can be revoked without
rotating every door:

```
PICO_DEVICE_KEYS=door-lab-a:<key>,door-lab-b:<key>
```

Generate each with `openssl rand -hex 32`. To revoke one device, delete its entry
and restart. With no keys configured the hardware endpoint is disabled rather
than left open.

**The controller holds no authority.** It reads lock state and drives a servo. It
cannot authenticate a person and cannot unlock anything the server has not
already unlocked. A compromised controller can misreport or ignore state for its
own door — nothing more. Mount it on the secure side of the door regardless.

---

## Monitoring

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness. Reports subsystem status and whether Redis is real or fallback |
| `GET /metrics` | Prometheus metrics. Gate with `METRICS_TOKEN` in production |

`/metrics` deliberately carries no per-person data — metrics endpoints are
routinely scraped into systems with looser access control than the application.

Watch for:

- `"redis": "fallback"` in `/health` — rate limiting and MFA enrollment do not
  work across multiple workers in this state
- `labsecure_auth_failures_total` rising — credential attack
- `labsecure_cameras_online` dropping — a camera or the network is down

Logs are structured JSON with a per-request `X-Request-ID`, and rotate at 10 MB
with 5 files kept.

---

## Things that must stay off in production

| Setting | Why |
|---|---|
| `ENABLE_SIM_CLOCK` | Moving the clock changes which schedules are active, and therefore which doors open |
| `APP_DEBUG` | Verbose logging, and relaxes the startup secret check |
| `COOKIE_SECURE=false` | Sends refresh tokens over plain HTTP. Only for an isolated network with no TLS |
| `access_control.enforce_liveness_on_unlock: false` | A photo or screen replay can open the door |

---

## Support expectations

The system fails secure, and the mechanical override covers total failure. That
is what makes a business-hours SLA honest.

- **Standard:** business hours, next-business-day response
- **Commit to response time, not resolution time** — publish both, guarantee the first
- Do not sell 24/7 until there is someone available to answer it
