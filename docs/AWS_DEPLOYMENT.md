# AWS deployment guide (optional, free-tier aware)

ContextBridge is local-first: **nothing here is required** for normal use. This guide covers the
optional AWS stack that hosts the dashboard and capture API on a small EC2 instance, stores an
optional S3 snapshot-sync bucket, and can use Amazon Bedrock for embeddings.

> **Status: implemented and offline-tested, not live-tested.** The CloudFormation template, deploy
> script and Bedrock backend are covered by 15 tests in `tests/test_cloud.py` using dry runs, a fake
> S3 stub and a fake Bedrock client. No real AWS account was available while building this, so a
> live `bucket`/`stack` run, first boot, SSH, live S3 sync and live Bedrock calls have **not** been
> verified against AWS. Treat the first deploy as a supervised setup step.
>
> **You must create the AWS account and credentials yourself.** An assistant cannot open an AWS
> account, accept its terms, enter payment details or create access keys for you. The commands
> below are what you run once your own account is ready.

---

## 1. What gets created (and what does not)

`deploy/aws/deploy.py` creates:

| Resource | Details |
| --- | --- |
| Private S3 bucket | Name defaults to `contextbridge-<account-id>-<region>`; public access blocked, AES256 default encryption, bucket-owner-enforced ownership. Holds the app bundle and optional sync snapshots under the sync prefix. |
| VPC + public subnet | `10.42.0.0/16`, public subnet `10.42.1.0/24`, internet gateway, route table. No NAT gateway. |
| Security group | Inbound SSH (22) only from `--ssh-cidr` (auto-detected as your public IP `/32` when omitted). Optional inbound 8765 from `--dashboard-cidr`; default is **SSH tunnel only**. All outbound allowed (needed for OS packages, PyPI, the model download, S3, Bedrock). |
| IAM role + instance profile | `s3:GetObject` on the deploy artifact key, `s3:GetObject`/`PutObject` under the sync prefix, `s3:ListBucket` limited to the sync prefix, and `bedrock:InvokeModel` on foundation models in the region. |
| One EC2 instance | Default `t4g.micro`, Ubuntu 22.04 LTS arm64 via the public SSM AMI, 20 GB encrypted gp3 root volume, public IPv4. |
| Runtime setup (first boot) | Installs `python3`, `python3-venv`, `python3-pip`, `python3-boto3`; downloads the bundle from S3; creates `/opt/contextbridge/venv`; `pip install "/opt/contextbridge/app[aws]"`; writes `/etc/contextbridge.env` (root-only, mode 600) with a random API token; installs and starts a `contextbridge` systemd service on `0.0.0.0:8765`. |

Not created: load balancer, TLS certificate, NAT gateway, RDS/DynamoDB, CloudFront, Route 53,
CloudWatch log groups, or a custom domain. The server is plain HTTP on port 8765.

### Cost and Free Tier reality check

- AWS Free Tier terms changed for accounts created after **2025-07-15**: new accounts use a
  credit-based free plan with a limited period, and credits can expire. Check the current AWS Free
  Tier page and Billing for **your** account.
- `t4g.micro` is a small ARM instance but is **not guaranteed** to be covered by every Free Tier
  offer.
- A public IPv4 address, the 20 GB gp3 EBS volume, S3 storage/requests and optional Bedrock tokens
  can add small charges.
- **Create an AWS Budget alarm before deploying** (for example USD 1–5, email alert). Billing →
  Budgets → Create budget is enough; you do not need any code for it.
- Teardown (section 9) deletes the stack, but the bucket and EC2 key pair are created outside
  CloudFormation and must be removed explicitly.

---

## 2. Prerequisites

On the machine you deploy from:

1. Python 3.10+ with this repository installed including the optional AWS extra:
   ```bash
   python -m pip install -e ".[aws]"
   ```
   This adds `boto3`. (`reportlab` is not needed for deployment.)
2. AWS credentials available through the standard boto3 chain — for example the AWS CLI
   (`aws configure`), environment variables (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
   `AWS_SESSION_TOKEN`, `AWS_REGION`), or AWS SSO. **Do not paste credentials into this repository
   or into chat.** If you use the AWS CLI only to configure credentials, installing it is optional;
   boto3 reads `~/.aws/credentials` without the CLI.
3. An IAM user/role you use for deployment with permission to manage the resources above. The
   script and CloudFormation call: STS `GetCallerIdentity`; S3 bucket create/configure/put;
   EC2 key-pair describe/create; CloudFormation create/update/describe/wait; IAM role/instance
   profile creation (via CloudFormation); EC2/VPC resource creation. Using a temporary
   administrative role with MFA for the deploy is the simplest reliable path; for ongoing use scope
   a policy to these services.
4. Your AWS account with MFA enabled on the root user, and a root access key **not** used for
   deployments.

No AWS credentials or CLI were available while building this project, so credentials are expected
to come from your own environment at deploy time.

---

## 3. Offline checks (no AWS account needed)

Try these first — they make no network or AWS calls:

```bash
python deploy/aws/deploy.py plan
python deploy/aws/deploy.py bundle
python deploy/aws/deploy.py bucket --dry-run
python deploy/aws/deploy.py stack --dry-run --ssh-cidr 203.0.113.10/32
```

- `plan` prints the resources, cost notes and the exact commands for your chosen region/stack.
- `bundle` builds a deterministic `deploy/aws/dist/contextbridge-app.tar.gz` containing
  `app/pyproject.toml`, `app/contextbridge/...` (no `__pycache__`, `.pyc`, databases or `.pem`).
- `--dry-run` prints the intended parameters and steps without creating anything.
- All commands accept `--region` (default `AWS_REGION`/`AWS_DEFAULT_REGION`, else `us-east-1`).

To run the tests behind those claims:

```bash
python -m unittest tests.test_cloud -v
```

---

## 4. Deploy, step by step

Run these from the repository root in PowerShell or bash. Replace the region if you prefer
another (some services/pricing vary by region).

### 4.1 Create and configure the private bucket

```bash
python deploy/aws/deploy.py bucket --region us-east-1
```

- If `--bucket` is omitted, the name is derived from your account id and region as
  `contextbridge-<account-id>-<region>`.
- The script creates the bucket if missing, blocks all public access, applies AES256 default
  encryption and (where supported) enforces bucket-owner ownership.
- Output is JSON: `{"action": "bucket", "bucket": "...", "region": "...", "created": true/false, "configured": true}`.
- Choose a different name with `--bucket <globally-unique-name>` if you want; bucket names are
  globally unique.

### 4.2 Create the stack

`stack` builds the bundle, uploads it to S3 (`contextbridge/deploy/contextbridge-app.tar.gz` by
default), creates the EC2 key pair if it does not already exist (saving the private key to
`deploy/aws/contextbridge-key.pem`, ignored by git), then creates or updates the CloudFormation
stack and waits for it to finish.

```bash
python deploy/aws/deploy.py stack --region us-east-1 --ssh-cidr <your-public-ip>/32
```

- If you omit `--ssh-cidr`, the script detects your current public IPv4 via
  `https://checkip.amazonaws.com` and uses `<ip>/32`.
- To also open port 8765 directly to your current IP, add `--dashboard-cidr <your-public-ip>/32`.
  **Leaving it out is safer** (SSH tunnel only).
- Useful options:
  - `--stack-name contextbridge` (default)
  - `--instance-type t4g.micro` (default; also `t4g.small`, `t4g.medium`)
  - `--embedder auto` (default; `model2vec`, `hash`, or `bedrock`)
  - `--bucket <name>` if you used a custom bucket
  - `--prefix contextbridge` (S3 sync prefix)
  - `--key-name contextbridge-key`, `--key-dir <dir>`
  - `--no-wait` to return right after starting create/update
- If the stack is already in a failed/in-progress state the script stops with a clear error; wait
  or delete the stack first.

The command prints JSON including `outputs` with:

| Output | Meaning |
| --- | --- |
| `InstanceId` | EC2 instance id |
| `PublicIp` / `PublicDnsName` | Public address of the server |
| `DashboardUrl` | `http://<public-dns>:8765/` — only reachable directly if `--dashboard-cidr` was set |
| `SshCommand` | `ssh -i deploy/aws/<key>.pem ubuntu@<ip>` |
| `SshTunnelCommand` | `ssh -i deploy/aws/<key>.pem -N -L 8765:127.0.0.1:8765 ubuntu@<ip>` |
| `TokenCommand` | Reads the generated API token from `/etc/contextbridge.env` on the server |
| `FirstBootLogCommand` | Tails `/var/log/contextbridge-userdata.log` |
| `SyncBucket` / `SyncPrefix` | Values already configured on the instance for snapshot sync |

### 4.3 Wait for first boot

CloudFormation reports the stack complete before the app is installed. The first-boot script
installs OS packages, Python wheels (including the embedding model dependencies) and starts the
service; allow roughly 2–5 minutes. Check progress with the `FirstBootLogCommand` output, for
example:

```bash
ssh -i deploy/aws/contextbridge-key.pem ubuntu@<PublicIp> \
  "sudo tail -n 100 /var/log/contextbridge-userdata.log; systemctl status contextbridge --no-pager"
```

Success looks like a line `ContextBridge first boot complete` in the log, the
`contextbridge.service` active, and the health endpoint answering. If it failed, the tail of the
log usually shows whether package installation or the S3 download failed.

### 4.4 Open the dashboard safely (SSH tunnel, recommended)

Start the tunnel from the `SshTunnelCommand` output and keep it running:

```bash
ssh -i deploy/aws/contextbridge-key.pem -N -L 8765:127.0.0.1:8765 ubuntu@<PublicIp>
```

Then open `http://127.0.0.1:8765` locally. The dashboard asks for the API token (`cb_token` in the
browser's local storage). Get the token with the `TokenCommand` output:

```bash
ssh -i deploy/aws/contextbridge-key.pem ubuntu@<PublicIp> \
  "sudo grep CONTEXTBRIDGE_API_TOKEN /etc/contextbridge.env"
```

Paste it into the dashboard unlock screen. The health endpoint
`http://127.0.0.1:8765/api/health` is unauthenticated, so you can check it with `curl` before
unlocking.

If you chose `--dashboard-cidr <your-ip>/32`, you can instead open
`http://<PublicIp>:8765/` directly from that IP. **The token travels over plain HTTP in that
mode.** Prefer the tunnel, and keep the dashboard CIDR restricted to your own address if you use
it.

### 4.5 Connect the Chrome extension

Extension Settings (see `docs/CAPTURE_API.md`):

- **API base URL**: `http://127.0.0.1:8765` while the SSH tunnel is running (or
  `http://<PublicIp>:8765` if you opened the dashboard CIDR directly).
- **API token**: the token from step 4.4.
- Click **Save & test connection**; it should show Connected.

The extension only sends to the configured API base. Its origin is `chrome-extension://...`,
which the server's CORS/origin allow-list already permits. The hosted server has a token, so it
refuses to bind a non-loopback address without one (no `CONTEXTBRIDGE_ALLOW_INSECURE=1` was set).

### 4.6 Optional: S3 snapshot sync between the hosted instance and your laptop

The hosted instance is already configured with:

```
CONTEXTBRIDGE_S3_BUCKET=contextbridge-<account-id>-<region>
CONTEXTBRIDGE_S3_PREFIX=contextbridge
CONTEXTBRIDGE_S3_REGION=<region>
CONTEXTBRIDGE_SYNC_DEVICE=aws-ec2
```

On the instance, run sync as the app's CLI (the env file is root-only, so source it inside a root
shell):

```bash
sudo bash -c 'set -a; . /etc/contextbridge.env; set +a;
  /opt/contextbridge/venv/bin/contextbridge sync'
```

(`sync` pulls, merges and pushes; `sync status` shows configuration. You can also use the
dashboard's API from your laptop; both write the same S3 object.)

On your laptop, set the bucket/region and make your own AWS credentials available (with S3 access
to the bucket/prefix), then run:

```bash
CONTEXTBRIDGE_S3_BUCKET=contextbridge-<account-id>-<region> \
CONTEXTBRIDGE_S3_REGION=<region> \
contextbridge sync
```

Available actions: `contextbridge sync` (pull + merge + push), `sync push`, `sync pull`, and
`sync status`. PowerShell: `$env:CONTEXTBRIDGE_S3_BUCKET="..."; contextbridge sync`.

What snapshot sync does:

- The local SQLite database remains the source of truth; sync is off unless
  `CONTEXTBRIDGE_S3_BUCKET` is set.
- A consistent copy is taken (WAL included) and sanitised: `PRAGMA secure_delete=ON`, then
  `api_token_hash`, `searches`, `embeddings` and `event_embeddings` are removed, followed by
  `VACUUM`. The API token hash and local search history **never** travel; vectors are excluded and
  recomputed on the machine that reads the snapshot.
- `pull`/`sync` merges without deleting local data: projects matched by name case-insensitively
  (local project settings win), raw capture events added or remapped by fingerprint, items resolved
  per item by newer `updated_at`, then shares, item sources, relations, feedback and preference
  settings added when their references exist locally. `api_token_hash` is never copied.
- After pulling/syncing, the CLI calls `Store.ensure_index()` so embeddings for merged items/events
  are regenerated locally (remote vectors are never imported).
- Each device keeps its own API token. If you pull a database snapshot onto a new machine, set a
  token there (or use `CONTEXTBRIDGE_API_TOKEN`) to protect its API.

### 4.7 Optional: Amazon Bedrock embeddings

The stack defaults to `CONTEXTBRIDGE_EMBEDDER=auto` (local model2vec, falling back to `hash`).
To use Bedrock:

1. In the AWS console, open Amazon Bedrock in your chosen region, request/enable access to the
   model (default `amazon.titan-embed-text-v2:0`), and review its per-token pricing.
2. Deploy with `--embedder bedrock`, or edit `/etc/contextbridge.env` on the server
   (`CONTEXTBRIDGE_EMBEDDER=bedrock`, optional `CONTEXTBRIDGE_BEDROCK_MODEL`,
   `CONTEXTBRIDGE_BEDROCK_REGION`, `CONTEXTBRIDGE_BEDROCK_DIM`) and `sudo systemctl restart contextbridge`.
3. The instance role already allows `bedrock:InvokeModel` on foundation models in its region.
4. The Bedrock backend also supports Cohere embedding models (it reads `embeddings` responses);
   set `CONTEXTBRIDGE_BEDROCK_MODEL` accordingly. `bedrock` falls back to `hash` if boto3 or
   credentials/model access fail, so check `contextbridge inspect` / logs to confirm which backend
   is active.
5. **Bedrock can incur charges.** The stack's default `auto` mode does not call Bedrock.

No credentials for Bedrock are stored by ContextBridge; boto3 uses the EC2 instance role on the
server and your normal AWS credential chain locally.

---

## 5. Operating the hosted server

Over SSH (`ssh -i deploy/aws/contextbridge-key.pem ubuntu@<PublicIp>`):

```bash
sudo systemctl status contextbridge --no-pager
sudo journalctl -u contextbridge -n 100 --no-pager
sudo systemctl restart contextbridge
sudo tail -n 100 /var/log/contextbridge-userdata.log
```

- Database: `/var/lib/contextbridge/contextbridge.db` (app user `ubuntu`).
- Environment file: `/etc/contextbridge.env` (root:root, mode 600) with the API token, DB path,
  embedder, Bedrock region, S3 sync values, `HF_HOME=/var/lib/contextbridge/hf` and
  `CONTEXTBRIDGE_SYNC_DEVICE=aws-ec2`.
- App directory and virtualenv: `/opt/contextbridge` and `/opt/contextbridge/venv`.
- The service runs `contextbridge serve --host 0.0.0.0 --port 8765` as `ubuntu`.
- The embedded background worker retries pending/failed captures every few seconds.

### Deploying new code later

CloudFormation **does not re-run EC2 UserData on an existing instance**, and `deploy.py stack` on an
existing stack updates parameters/template rather than replacing your running app. To update code
on the running server:

```bash
# 1. Build and upload a fresh bundle (or run `deploy.py stack` again)
python deploy/aws/deploy.py bundle

# 2. Copy it to the server and reinstall the package
scp -i deploy/aws/contextbridge-key.pem deploy/aws/dist/contextbridge-app.tar.gz ubuntu@<PublicIp>:/tmp/
ssh -i deploy/aws/contextbridge-key.pem ubuntu@<PublicIp> \
  "sudo rm -rf /opt/contextbridge/app && sudo tar -xzf /tmp/contextbridge-app.tar.gz -C /opt/contextbridge && \
   sudo /opt/contextbridge/venv/bin/pip install --no-cache-dir '/opt/contextbridge/app[aws]' && \
   sudo systemctl restart contextbridge"
```

Alternatively, delete the stack and deploy again from scratch to exercise first-boot setup.
Changing `Embedder` or other parameters on the stack update does not rewrite
`/etc/contextbridge.env` on the existing instance; edit it over SSH and restart as shown in 4.7.

---

## 6. Security notes (read before exposing anything)

- **Plain HTTP.** The built-in server speaks HTTP, not HTTPS. With the default tunnel-only setup,
  traffic to port 8765 stays inside the SSH tunnel. With `--dashboard-cidr`, the API token and all
  captured memory cross the internet unencrypted. If you need direct remote access, put a TLS
  reverse proxy in front of port 8765 and do not open 8765 broadly.
- **Never use `--ssh-cidr 0.0.0.0/0` or `--dashboard-cidr 0.0.0.0/0` on a whim.** SSH is protected
  by your key; port 8765 is protected only by the API token.
- **Token handling.** The API token is generated on first boot with `secrets.token_urlsafe(32)`,
  stored only on the server in a root-only env file and in the browser/extension storage where you
  paste it. Locally generated tokens are stored as SHA-256 hashes and compared with
  `hmac.compare_digest`; env `CONTEXTBRIDGE_API_TOKEN` takes precedence over stored hashes.
  Rotate by editing `/etc/contextbridge.env` and restarting (and re-pasting in clients), or clear
  the stored token hash via the dashboard/CLI.
- **S3 bucket is private** (public access blocked, AES256, bucket-owner enforced). Sync snapshots
  contain your projects and memory, so keep the bucket private and restrict IAM access to it.
  Snapshots exclude the API token hash, search logs and vectors, but they **do** include projects,
  items, captures, shares, relations, feedback and settings.
- **Privacy policy applies on the server too.** Pause, per-source switches, excluded domains,
  secret redaction and sensitive-page blocking run in the API pipeline regardless of what the
  browser sends. See `docs/CAPTURE_API.md`.
- **Instance role is narrow** but allows `s3:GetObject` on the artifact and read/write/list under
  the sync prefix plus optional Bedrock `InvokeModel`; it is not an administrator role.
- **No account system / multi-user isolation.** There is one API token, so anyone with the token
  can read/write the whole database. This is a personal/team memory server, not multi-tenant SaaS.

---

## 7. Troubleshooting

| Symptom | Check |
| --- | --- |
| `stack` fails with credentials/region errors | Credentials in the boto3 chain, IAM permissions, `--region`, MFA/session expiry. |
| Bucket name taken | `BucketAlreadyExists`: pass `--bucket <another-globally-unique-name>` consistently to `bucket` and `stack`. |
| Dashboard not reachable after stack completes | First boot may still be running; use `FirstBootLogCommand`. Then confirm `contextbridge.service` is active. |
| `curl http://127.0.0.1:8765/api/health` fails through tunnel | Ensure tunnel is running on the same local port and the service is listening on the instance: `ss -ltnp | grep 8765`. |
| `401` from API/extension | Missing/wrong token; re-read with `TokenCommand`. Env token takes precedence if configured. |
| `403` origin error in browser | Call the API from the dashboard's own origin, `chrome-extension://` extension, loopback, or an origin listed in `CONTEXTBRIDGE_ALLOWED_ORIGINS`. |
| `415` on POST | Send `Content-Type: application/json`. |
| Model download slow/failed on first boot | The instance needs outbound internet; check the log. `auto` falls back to `hash` only after model2vec load fails; redeploy with `--embedder hash` if you need no model download. |
| S3 sync `status` says disabled | `CONTEXTBRIDGE_S3_BUCKET` not exported in that shell; source `/etc/contextbridge.env` (server) or set env locally. |
| Stack update errors with "No updates are to be performed" | Handled by the script as `stack_action: unchanged`. |
| Stack in `ROLLBACK_COMPLETE` | Delete the failed stack, then deploy again. |

---

## 8. What tests cover vs. what is untested live

Covered offline (run `python -m unittest tests.test_cloud -v`):

- `deploy.py plan` output (resources, cost notes, commands, placeholder bucket).
- Deterministic bundle build and contents (no caches/databases/keys).
- `bucket --dry-run` and `stack --dry-run` (no AWS calls).
- Bucket configuration calls against a stubbed S3 client (public access block, AES256 encryption,
  ownership controls, error handling).
- Input validation (bucket/stack/CIDR/instance/embedder names).
- CloudFormation template structure: required resources, outputs, conditions, IAM policy
  statements, instance properties, security-group rules, UserData content.
- Bedrock embeddings request/response handling with injected fake clients (Titan and Cohere
  shapes), env configuration and fallback behavior.
- S3 sync against a local stub (`demo/s3_stub.py`): sanitisation/exclusions, merge rules,
  fingerprint remapping, reindex flag.

**Not covered because no live AWS account was used:** real S3 bucket creation, real CloudFormation
create/update/delete, first-boot UserData execution, systemd startup, SSH/tunnel connectivity,
real S3 sync between machines, real Bedrock model access or billing, and AWS Free Tier eligibility
for your account. Validate these in your own account with a small budget alarm first.

---

## 9. Teardown (stop all charges)

Delete the stack first, then the bucket objects/bucket and the EC2 key pair, and remove the local
key file:

```bash
aws cloudformation delete-stack --stack-name contextbridge --region us-east-1
aws cloudformation wait stack-delete-complete --stack-name contextbridge --region us-east-1

aws s3 rm s3://contextbridge-<account-id>-<region> --recursive
aws s3 rb s3://contextbridge-<account-id>-<region>

aws ec2 delete-key-pair --key-name contextbridge-key --region us-east-1
```

If you do not have the AWS CLI, do the same in the AWS Console: CloudFormation → delete the stack;
S3 → empty and delete the bucket; EC2 → Key Pairs → delete `contextbridge-key`. Also delete
`deploy/aws/contextbridge-key.pem` locally if you no longer need it. Finally, check Billing/Budgets
to confirm no resources (for example an Elastic IP or leftover bucket) remain.

If you enabled Bedrock or a budget alarm, review those separately — deleting the stack removes the
EC2 instance, its volume, IAM role/profile, security group, subnet/VPC and internet gateway.

---

## 10. Environment reference

### Deploy script

- `AWS_REGION` / `AWS_DEFAULT_REGION` — region when `--region` is omitted (fallback `us-east-1`).
- Standard AWS credential chain — `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`,
  `AWS_SESSION_TOKEN`, `AWS_PROFILE`, `~/.aws/credentials`, SSO, or instance role.
- Bucket name default: `contextbridge-<account-id>-<region>`.
- Defaults: stack `contextbridge`, key `contextbridge-key` saved to
  `deploy/aws/contextbridge-key.pem`, embedder `auto`, prefix `contextbridge`, artifact key
  `contextbridge/deploy/contextbridge-app.tar.gz`, bundle output
  `deploy/aws/dist/contextbridge-app.tar.gz`.

### Server environment written to `/etc/contextbridge.env` by UserData

```
CONTEXTBRIDGE_DB=/var/lib/contextbridge/contextbridge.db
CONTEXTBRIDGE_API_TOKEN=<generated on first boot>
CONTEXTBRIDGE_EMBEDDER=<Embedder parameter: auto|model2vec|hash|bedrock>
CONTEXTBRIDGE_BEDROCK_REGION=<stack region>
CONTEXTBRIDGE_S3_BUCKET=<bucket>
CONTEXTBRIDGE_S3_PREFIX=<SyncPrefix>
CONTEXTBRIDGE_S3_REGION=<stack region>
CONTEXTBRIDGE_SYNC_DEVICE=aws-ec2
HF_HOME=/var/lib/contextbridge/hf
```

Optional for Bedrock: `CONTEXTBRIDGE_BEDROCK_MODEL` (default `amazon.titan-embed-text-v2:0`),
`CONTEXTBRIDGE_BEDROCK_DIM`. Optional locally: `CONTEXTBRIDGE_S3_ENDPOINT` for S3-compatible
endpoints.

### Related docs

- `docs/CAPTURE_API.md` — API, pipeline, extension, auth, privacy.
- `docs/MCP.md` — MCP server tools/resources/prompts and client setup.
- `docs/IMPLEMENTATION_STATUS.md` — phase-by-phase status, tests and honest limits.
