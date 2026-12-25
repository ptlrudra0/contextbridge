#!/usr/bin/env python3
"""Deploy ContextBridge's optional low-cost AWS stack.

The local-only product never needs this script. It exists for hosting the
dashboard/capture API on a small EC2 instance and for optional S3 snapshot
sync and Bedrock embeddings.

Commands:
    plan      show what would be created, costs to watch, and exact commands
    bundle    build the deployable application tarball locally (offline)
    bucket    create/configure the private S3 bucket (needs AWS credentials)
    stack     upload the bundle, create/update the CloudFormation stack, wait

Try anything without an AWS account first:

    python deploy/aws/deploy.py plan
    python deploy/aws/deploy.py bundle
    python deploy/aws/deploy.py bucket --dry-run
    python deploy/aws/deploy.py stack --dry-run --ssh-cidr 203.0.113.10/32

Passing ``--dry-run`` to ``bucket`` or ``stack`` makes no AWS calls and requires
no credentials. Real ``bucket``/``stack`` runs use the normal boto3 credential
chain (environment variables, ~/.aws/credentials, SSO, or an instance role).
This script never stores or prints AWS credentials. The generated application
API token is created on the server at first boot and is never known to this
script.

AWS Free Tier terms depend on when an account was created and can change;
verify current pricing and add an AWS Budget alarm before deploying.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import ipaddress
import json
import os
import re
import sys
import tarfile
import urllib.request
from pathlib import Path
from typing import Any

DEPLOY_DIR = Path(__file__).resolve().parent
ROOT = DEPLOY_DIR.parents[1]
TEMPLATE = DEPLOY_DIR / "cloudformation.yaml"
BUNDLE_NAME = "contextbridge-app.tar.gz"
DEFAULT_BUNDLE = DEPLOY_DIR / "dist" / BUNDLE_NAME
DEFAULT_STACK = "contextbridge"
DEFAULT_KEY = "contextbridge-key"
DEFAULT_ARTIFACT_KEY = "contextbridge/deploy/contextbridge-app.tar.gz"
DEFAULT_PREFIX = "contextbridge"
DEFAULT_INSTANCE_TYPE = "t4g.micro"
DEFAULT_EMBEDDER = "auto"
DEFAULT_REGION = "us-east-1"
INSTANCE_TYPES = ("t4g.micro", "t4g.small", "t4g.medium")
EMBEDDERS = ("auto", "model2vec", "hash", "bedrock")

_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_STACK_RE = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,127}$")
_PREFIX_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_ARTIFACT_KEY_RE = re.compile(r"^[A-Za-z0-9._/-]+$")


# --------------------------------------------------------------------- helpers


def _region(args: argparse.Namespace) -> str:
    return (
        getattr(args, "region", None)
        or os.environ.get("AWS_REGION")
        or os.environ.get("AWS_DEFAULT_REGION")
        or DEFAULT_REGION
    ).strip()


def _norm_prefix(value: str) -> str:
    text = (value or "").strip().strip("/")
    if not text:
        return DEFAULT_PREFIX
    if ".." in text.split("/") or not _PREFIX_RE.match(text):
        raise ValueError(f"invalid S3 prefix {value!r}")
    return text


def _validate_bucket_name(bucket: str) -> str:
    name = (bucket or "").strip()
    if not _BUCKET_RE.match(name) or ".." in name:
        raise ValueError(
            f"invalid S3 bucket name {bucket!r}: use lowercase letters, digits, dots and hyphens"
        )
    return name


def _validate_stack_name(name: str) -> str:
    text = (name or "").strip()
    if not _STACK_RE.match(text):
        raise ValueError(f"invalid stack name {name!r} (letters, digits, hyphens; start with a letter)")
    return text


def _validate_cidr(value: str, label: str, allow_empty: bool = False) -> str:
    text = (value or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ValueError(f"{label} is required, e.g. 203.0.113.10/32")
    try:
        net = ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(f"invalid {label} {value!r}: {exc}") from exc
    if net.version != 4:
        raise ValueError(f"{label} must be an IPv4 CIDR, got {value!r}")
    return str(net)


def _artifact_key(value: str) -> str:
    text = (value or "").strip().lstrip("/")
    if not text or ".." in text.split("/") or not _ARTIFACT_KEY_RE.match(text):
        raise ValueError(f"invalid artifact key {value!r}")
    return text


def _default_bucket_name(account_id: str, region: str) -> str:
    candidate = f"contextbridge-{account_id}-{region}".lower()
    return _validate_bucket_name(candidate)


def _bucket_placeholder(region: str) -> str:
    return f"contextbridge-<account-id>-{region}"


def _key_file(key_name: str, key_dir: str | None) -> Path:
    directory = Path(key_dir).expanduser().resolve() if key_dir else DEPLOY_DIR
    return directory / f"{key_name}.pem"


def _client_error_code(exc: Exception) -> tuple[str, str]:
    response = getattr(exc, "response", None) or {}
    error = response.get("Error") or {}
    return str(error.get("Code") or ""), str(error.get("Message") or exc)


def _session(region: str):
    """Create a boto3 session lazily, so offline commands need no AWS SDK."""
    import boto3  # optional dependency: pip install -e ".[aws]"

    return boto3.session.Session(region_name=region)


# --------------------------------------------------------------------- bundle


def _bundle_files(root: Path) -> list[Path]:
    root = root.resolve()
    files: list[Path] = []
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        candidate = root / name
        if candidate.is_file():
            files.append(candidate)
    pkg = root / "contextbridge"
    if not pkg.is_dir():
        raise RuntimeError(f"package directory not found: {pkg}")
    for path in pkg.rglob("*"):
        if not path.is_file():
            continue
        parts = set(path.relative_to(root).parts)
        if "__pycache__" in parts or ".pytest_cache" in parts:
            continue
        if path.suffix in (".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".pem"):
            continue
        files.append(path)
    return sorted(set(files), key=lambda p: p.relative_to(root).as_posix())


def build_bundle(output: str | os.PathLike | None = None, root: str | os.PathLike | None = None) -> dict[str, Any]:
    """Build a deterministic tar.gz with app/pyproject.toml and app/contextbridge/."""
    root_path = Path(root).resolve() if root else ROOT
    out = Path(output).expanduser().resolve() if output else DEFAULT_BUNDLE
    out.parent.mkdir(parents=True, exist_ok=True)
    files = _bundle_files(root_path)

    with open(out, "wb") as raw:
        gz = gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0, compresslevel=9)
        try:
            with tarfile.open(fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
                for path in files:
                    rel = path.relative_to(root_path).as_posix()
                    data = path.read_bytes()
                    info = tarfile.TarInfo(name=f"app/{rel}")
                    info.size = len(data)
                    info.mtime = 0
                    info.mode = 0o644
                    info.uid = 0
                    info.gid = 0
                    info.uname = ""
                    info.gname = ""
                    tar.addfile(info, io.BytesIO(data))
        finally:
            gz.close()

    raw_bytes = out.read_bytes()
    return {
        "action": "bundle",
        "path": str(out),
        "bytes": len(raw_bytes),
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "file_count": len(files),
        "files": [f"app/{p.relative_to(root_path).as_posix()}" for p in files],
    }


# ----------------------------------------------------------------- AWS bucket


def resolve_bucket(args: argparse.Namespace, session) -> str:
    if getattr(args, "bucket", None):
        return _validate_bucket_name(args.bucket)
    identity = session.client("sts").get_caller_identity()
    return _default_bucket_name(str(identity["Account"]), _region(args))


def ensure_bucket(session, bucket: str, region: str) -> dict[str, Any]:
    from botocore.exceptions import ClientError

    s3 = session.client("s3")
    created = False
    try:
        s3.head_bucket(Bucket=bucket)
    except ClientError as exc:
        code, message = _client_error_code(exc)
        status = (getattr(exc, "response", None) or {}).get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in ("404", "NoSuchBucket", "NotFound") or status == 404:
            kwargs: dict[str, Any] = {"Bucket": bucket}
            if region != "us-east-1":
                kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
            try:
                s3.create_bucket(**kwargs)
                created = True
            except ClientError as create_exc:
                ccode, cmsg = _client_error_code(create_exc)
                if ccode == "BucketAlreadyOwnedByYou":
                    created = False
                elif ccode == "BucketAlreadyExists":
                    raise RuntimeError(
                        f"bucket {bucket!r} already exists in another AWS account; choose another name with --bucket"
                    ) from create_exc
                else:
                    raise RuntimeError(f"could not create bucket {bucket!r}: {ccode}: {cmsg}") from create_exc
        elif code in ("403", "AccessDenied"):
            raise RuntimeError(
                f"bucket {bucket!r} exists but is not accessible with these credentials"
            ) from exc
        else:
            raise RuntimeError(f"could not check bucket {bucket!r}: {code}: {message}") from exc

    # Keep the bucket private. Sync snapshots contain project memory.
    s3.put_public_access_block(
        Bucket=bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_encryption(
        Bucket=bucket,
        ServerSideEncryptionConfiguration={
            "Rules": [
                {
                    "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
                    "BucketKeyEnabled": False,
                }
            ]
        },
    )
    try:
        s3.put_bucket_ownership_controls(
            Bucket=bucket,
            OwnershipControls={"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
        )
    except ClientError:
        # Older buckets/partitions may not support this call; privacy and
        # encryption settings above are the important ones.
        pass
    return {"bucket": bucket, "region": region, "created": created, "configured": True}


def _upload_bundle(session, bucket: str, key: str, bundle_path: Path) -> dict[str, Any]:
    data = bundle_path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    session.client("s3").put_object(
        Bucket=bucket,
        Key=key,
        Body=data,
        ContentType="application/gzip",
        ServerSideEncryption="AES256",
    )
    return {"bucket": bucket, "key": key, "bytes": len(data), "sha256": digest}


# ------------------------------------------------------------------ EC2 key


def detect_public_cidr() -> str:
    """Detect this machine's public IPv4 for the SSH ingress rule."""
    try:
        with urllib.request.urlopen("https://checkip.amazonaws.com", timeout=6) as response:
            text = response.read().decode("utf-8", "replace").strip()
        address = ipaddress.ip_address(text)
        if address.version != 4:
            raise ValueError("not an IPv4 address")
        return f"{address}/32"
    except Exception as exc:
        raise RuntimeError(
            "could not auto-detect your public IP; pass --ssh-cidr <your-ip>/32 "
            f"(or --ssh-cidr 0.0.0.0/0 if you understand the risk): {exc}"
        ) from exc


def ensure_key_pair(session, key_name: str, key_file: Path) -> dict[str, Any]:
    from botocore.exceptions import ClientError

    ec2 = session.client("ec2")
    exists = False
    try:
        ec2.describe_key_pairs(KeyNames=[key_name])
        exists = True
    except ClientError as exc:
        code, _ = _client_error_code(exc)
        if code != "InvalidKeyPair.NotFound":
            raise
    if exists:
        return {
            "key_name": key_name,
            "created": False,
            "key_file": str(key_file) if key_file.exists() else None,
        }
    response = ec2.create_key_pair(KeyName=key_name)
    key_file.parent.mkdir(parents=True, exist_ok=True)
    key_file.write_text(response["KeyMaterial"], encoding="utf-8")
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return {"key_name": key_name, "created": True, "key_file": str(key_file)}


# ------------------------------------------------------------------- plans


def build_plan(args: argparse.Namespace) -> dict[str, Any]:
    region = _region(args)
    stack_name = _validate_stack_name(getattr(args, "stack_name", DEFAULT_STACK))
    prefix = _norm_prefix(getattr(args, "prefix", DEFAULT_PREFIX))
    artifact_key = _artifact_key(getattr(args, "artifact_key", DEFAULT_ARTIFACT_KEY))
    instance_type = getattr(args, "instance_type", DEFAULT_INSTANCE_TYPE)
    embedder = getattr(args, "embedder", DEFAULT_EMBEDDER)
    key_name = (getattr(args, "key_name", None) or DEFAULT_KEY).strip()
    explicit_bucket = getattr(args, "bucket", None)
    bucket = _validate_bucket_name(explicit_bucket) if explicit_bucket else _bucket_placeholder(region)
    ssh_cidr = getattr(args, "ssh_cidr", None)
    if ssh_cidr:
        ssh_cidr = _validate_cidr(ssh_cidr, "--ssh-cidr")
    dashboard_cidr = _validate_cidr(
        getattr(args, "dashboard_cidr", "") or "", "--dashboard-cidr", allow_empty=True
    )
    bundle_path = (
        Path(args.bundle_output).expanduser().resolve()
        if getattr(args, "bundle_output", None)
        else DEFAULT_BUNDLE
    )
    key_file = _key_file(key_name, getattr(args, "key_dir", None))
    bucket_flag = f" --bucket {explicit_bucket}" if explicit_bucket else ""
    ssh_hint = ssh_cidr or "<your-public-ip>/32"
    dash_flag = f" --dashboard-cidr {dashboard_cidr}" if dashboard_cidr else ""
    base = "python deploy/aws/deploy.py"
    commands = [
        f"{base} bundle --output {bundle_path.as_posix()}",
        f"{base} bucket --region {region}{bucket_flag}",
        (
            f"{base} stack --region {region}{bucket_flag} --stack-name {stack_name} "
            f"--instance-type {instance_type} --embedder {embedder} "
            f"--ssh-cidr {ssh_hint}{dash_flag}"
        ),
        f"# then read the stack outputs for SSH tunnel, first-boot log and token commands",
        f"# teardown: aws cloudformation delete-stack --stack-name {stack_name} --region {region}",
        f"#          aws s3 rm s3://{bucket if explicit_bucket else '<bucket>'} --recursive",
        f"#          aws s3 rb s3://{bucket if explicit_bucket else '<bucket>'}",
    ]
    return {
        "action": "plan",
        "offline": True,
        "region": region,
        "stack_name": stack_name,
        "bucket": bucket,
        "bucket_is_placeholder": not bool(explicit_bucket),
        "prefix": prefix,
        "artifact_key": artifact_key,
        "bundle_path": str(bundle_path),
        "template": str(TEMPLATE),
        "instance_type": instance_type,
        "embedder": embedder,
        "key_name": key_name,
        "key_file": str(key_file),
        "ssh_cidr": ssh_cidr or "auto-detected public IP /32",
        "dashboard_cidr": dashboard_cidr,
        "dashboard_access": (
            f"direct port 8765 from {dashboard_cidr}" if dashboard_cidr else "SSH tunnel only (no direct dashboard ingress)"
        ),
        "commands": commands,
        "resources": [
            "one private S3 bucket (AES256 default encryption, public access blocked) for the deploy bundle and optional sync snapshots",
            "CloudFormation stack: VPC, public subnet, internet gateway, route table, security group, IAM role/instance profile, one EC2 instance",
            "systemd service 'contextbridge' running `contextbridge serve --host 0.0.0.0 --port 8765`",
            "first-boot generated API token in /etc/contextbridge.env (root-only, never known to this script)",
            "no load balancer, no NAT gateway, no RDS/DynamoDB, no CloudFront distribution",
        ],
        "cost_notes": [
            "AWS Free Tier terms depend on when the account was created; accounts created after 2025-07-15 use the credit-based free plan with a limited period, and credits can expire.",
            "t4g.micro is a low-cost ARM instance but is not guaranteed to be covered by every Free Tier offer; check the AWS Pricing Calculator and Free Tier page for your account.",
            "A public IPv4 address, the 20 GB gp3 EBS volume, S3 storage/requests and optional Bedrock tokens can add small charges.",
            "Create an AWS Budget alarm (for example USD 1-5) before deploying so a forgotten instance or sync cannot run up a bill.",
            "Teardown removes the stack and bucket; S3 snapshots are deleted only when you delete the bucket/objects.",
        ],
        "notes": [
            "This plan command is offline: no AWS credentials or network calls are used.",
            "The API token is sent over plain HTTP on port 8765; prefer the SSH tunnel (default, no dashboard ingress) or restrict --dashboard-cidr to your own IP.",
            "First boot installs Python packages for a few minutes after CloudFormation reports the stack complete; check the first-boot log command from the outputs.",
            "CloudFormation updates do not re-run EC2 UserData on an existing instance; replacing the instance or updating over SSH is needed to deploy new app code later.",
        ],
    }


def _format_plan(plan: dict[str, Any]) -> str:
    lines = [
        "ContextBridge AWS deployment plan (offline; no AWS calls made)",
        "",
        f"Region:          {plan['region']}",
        f"Stack:           {plan['stack_name']}",
        f"Bucket:          {plan['bucket']}",
        f"Sync prefix:     {plan['prefix']}",
        f"Artifact key:    {plan['artifact_key']}",
        f"Bundle path:     {plan['bundle_path']}",
        f"Instance:        {plan['instance_type']} (Ubuntu 22.04 LTS arm64 via SSM public AMI)",
        f"Embedder:        {plan['embedder']} (auto | model2vec | hash | bedrock)",
        f"Key pair:        {plan['key_name']} -> {plan['key_file']} (created if missing)",
        f"SSH ingress:     {plan['ssh_cidr']} on port 22",
        f"Dashboard:       {plan['dashboard_access']}",
        "API token:       generated on first boot in /etc/contextbridge.env; never handled by this script",
        "",
        "What gets created:",
    ]
    lines += [f"  - {item}" for item in plan["resources"]]
    lines += ["", "Cost notes (check current AWS Free Tier / Billing before deploying):"]
    lines += [f"  - {item}" for item in plan["cost_notes"]]
    lines += ["", "Commands:"]
    lines += [f"  {cmd}" for cmd in plan["commands"]]
    lines += ["", "Notes:"]
    lines += [f"  - {item}" for item in plan["notes"]]
    return "\n".join(lines)


# ----------------------------------------------------------------- commands


def cmd_plan(args: argparse.Namespace) -> None:
    plan = build_plan(args)
    if getattr(args, "json", False):
        print(json.dumps(plan, indent=2))
    else:
        print(_format_plan(plan))


def cmd_bundle(args: argparse.Namespace) -> None:
    result = build_bundle(getattr(args, "output", None))
    print(json.dumps(result, indent=2))


def cmd_bucket(args: argparse.Namespace) -> None:
    region = _region(args)
    explicit = getattr(args, "bucket", None)
    bucket = _validate_bucket_name(explicit) if explicit else _bucket_placeholder(region)
    if getattr(args, "dry_run", False):
        print(
            json.dumps(
                {
                    "action": "bucket",
                    "dry_run": True,
                    "region": region,
                    "bucket": bucket,
                    "bucket_is_placeholder": not bool(explicit),
                    "steps": [
                        "resolve account id with STS if --bucket was omitted",
                        "create the private S3 bucket if it does not exist",
                        "block all public access, enable AES256 default encryption, enforce bucket-owner ownership",
                    ],
                },
                indent=2,
            )
        )
        return
    session = _session(region)
    if not explicit:
        bucket = resolve_bucket(args, session)
    result = ensure_bucket(session, bucket, region)
    print(json.dumps({"action": "bucket", **result}, indent=2))


def _stack_outputs(stack: dict[str, Any]) -> dict[str, str]:
    return {entry["OutputKey"]: entry["OutputValue"] for entry in stack.get("Outputs") or []}


def _describe_stack(cfn, name: str) -> dict[str, Any] | None:
    from botocore.exceptions import ClientError

    try:
        response = cfn.describe_stacks(StackName=name)
        stacks = response.get("Stacks") or []
        return stacks[0] if stacks else None
    except ClientError as exc:
        code, message = _client_error_code(exc)
        if code == "ValidationError" and "does not exist" in message:
            return None
        raise RuntimeError(f"could not describe stack {name!r}: {code}: {message}") from exc


def _wait_for_stack(cfn, name: str, waiter_name: str) -> None:
    cfn.get_waiter(waiter_name).wait(
        StackName=name,
        WaiterConfig={"Delay": 10, "MaxAttempts": 120},
    )


def _stack_parameters(
    args: argparse.Namespace,
    bucket: str,
    artifact_key: str,
    ssh_cidr: str,
    dashboard_cidr: str,
) -> list[dict[str, str]]:
    return [
        {"ParameterKey": "ArtifactBucket", "ParameterValue": bucket},
        {"ParameterKey": "ArtifactKey", "ParameterValue": artifact_key},
        {"ParameterKey": "SyncPrefix", "ParameterValue": _norm_prefix(args.prefix)},
        {"ParameterKey": "InstanceType", "ParameterValue": args.instance_type},
        {"ParameterKey": "KeyName", "ParameterValue": args.key_name},
        {"ParameterKey": "SshCidr", "ParameterValue": ssh_cidr},
        {"ParameterKey": "DashboardCidr", "ParameterValue": dashboard_cidr},
        {"ParameterKey": "Embedder", "ParameterValue": args.embedder},
    ]


def cmd_stack(args: argparse.Namespace) -> None:
    from botocore.exceptions import ClientError

    region = _region(args)
    stack_name = _validate_stack_name(args.stack_name)
    prefix = _norm_prefix(args.prefix)
    artifact_key = _artifact_key(args.artifact_key)
    if args.instance_type not in INSTANCE_TYPES:
        raise ValueError(f"unsupported instance type {args.instance_type!r}; choose from {', '.join(INSTANCE_TYPES)}")
    if args.embedder not in EMBEDDERS:
        raise ValueError(f"unsupported embedder {args.embedder!r}; choose from {', '.join(EMBEDDERS)}")
    key_name = (args.key_name or DEFAULT_KEY).strip()
    if not key_name:
        raise ValueError("--key-name cannot be empty")
    explicit_bucket = getattr(args, "bucket", None)
    if explicit_bucket:
        _validate_bucket_name(explicit_bucket)
    ssh_given = args.ssh_cidr or None
    if ssh_given:
        ssh_given = _validate_cidr(ssh_given, "--ssh-cidr")
    dashboard_cidr = _validate_cidr(args.dashboard_cidr or "", "--dashboard-cidr", allow_empty=True)
    bundle_path = (
        Path(args.bundle_output).expanduser().resolve() if args.bundle_output else DEFAULT_BUNDLE
    )
    key_file = _key_file(key_name, args.key_dir)
    if not TEMPLATE.is_file():
        raise RuntimeError(f"CloudFormation template not found: {TEMPLATE}")

    if args.dry_run:
        bucket = explicit_bucket or _bucket_placeholder(region)
        ssh_display = ssh_given or "<auto-detected-public-ip>/32"
        parameters = _stack_parameters(
            argparse.Namespace(
                prefix=prefix,
                instance_type=args.instance_type,
                key_name=key_name,
                embedder=args.embedder,
            ),
            bucket=bucket,
            artifact_key=artifact_key,
            ssh_cidr=ssh_display,
            dashboard_cidr=dashboard_cidr,
        )
        print(
            json.dumps(
                {
                    "action": "stack",
                    "dry_run": True,
                    "region": region,
                    "stack_name": stack_name,
                    "bucket": bucket,
                    "bucket_is_placeholder": not bool(explicit_bucket),
                    "template": str(TEMPLATE),
                    "bundle_path": str(bundle_path),
                    "artifact_key": artifact_key,
                    "key_name": key_name,
                    "key_file": str(key_file),
                    "parameters": parameters,
                    "steps": [
                        f"bundle {ROOT} into {bundle_path}",
                        f"upload the bundle to s3://{bucket}/{artifact_key}",
                        f"ensure EC2 key pair {key_name!r} exists; if missing save the private key to {key_file}",
                        f"create or update CloudFormation stack {stack_name!r} in {region} with the parameters above",
                        "wait for stack completion and print outputs (dashboard, tunnel, token and first-boot log commands)",
                    ],
                    "notes": [
                        "Dry run: no AWS calls, no bundle written, no key pair created.",
                        "Real run needs AWS credentials; see docs/AWS_DEPLOYMENT.md.",
                    ],
                },
                indent=2,
            )
        )
        return

    session = _session(region)
    bucket = explicit_bucket or resolve_bucket(args, session)
    ssh_cidr = ssh_given or detect_public_cidr()
    dashboard_cidr = _validate_cidr(dashboard_cidr, "--dashboard-cidr", allow_empty=True)

    bundle = build_bundle(bundle_path)
    uploaded = _upload_bundle(session, bucket, artifact_key, bundle_path)
    key_info = ensure_key_pair(session, key_name, key_file)
    parameters = _stack_parameters(args, bucket, artifact_key, ssh_cidr, dashboard_cidr)
    template_body = TEMPLATE.read_text(encoding="utf-8")
    cfn = session.client("cloudformation")
    stack = _describe_stack(cfn, stack_name)
    action = "create"
    wait = not args.no_wait

    if stack is None:
        try:
            cfn.create_stack(
                StackName=stack_name,
                TemplateBody=template_body,
                Parameters=parameters,
                Capabilities=["CAPABILITY_IAM"],
                OnFailure="ROLLBACK",
                Tags=[{"Key": "Project", "Value": "ContextBridge"}],
            )
        except ClientError as exc:
            code, message = _client_error_code(exc)
            raise RuntimeError(f"create_stack failed: {code}: {message}") from exc
        if wait:
            _wait_for_stack(cfn, stack_name, "stack_create_complete")
    else:
        status = str(stack.get("StackStatus") or "")
        if status in ("ROLLBACK_COMPLETE", "CREATE_FAILED", "DELETE_COMPLETE"):
            raise RuntimeError(
                f"stack {stack_name!r} is in {status}; delete it or choose another --stack-name before deploying"
            )
        if status.endswith("_IN_PROGRESS"):
            raise RuntimeError(
                f"stack {stack_name!r} is already {status}; wait for it to settle, then rerun"
            )
        action = "update"
        try:
            cfn.update_stack(
                StackName=stack_name,
                TemplateBody=template_body,
                Parameters=parameters,
                Capabilities=["CAPABILITY_IAM"],
                Tags=[{"Key": "Project", "Value": "ContextBridge"}],
            )
            if wait:
                _wait_for_stack(cfn, stack_name, "stack_update_complete")
        except ClientError as exc:
            code, message = _client_error_code(exc)
            if "No updates are to be performed" in message:
                action = "unchanged"
            else:
                raise RuntimeError(f"update_stack failed: {code}: {message}") from exc

    outputs: dict[str, str] = {}
    if wait:
        final = _describe_stack(cfn, stack_name)
        if final:
            outputs = _stack_outputs(final)
    result = {
        "action": "stack",
        "stack_action": action,
        "dry_run": False,
        "region": region,
        "stack_name": stack_name,
        "bucket": bucket,
        "artifact_key": artifact_key,
        "bundle": bundle,
        "upload": uploaded,
        "key": key_info,
        "ssh_cidr": ssh_cidr,
        "dashboard_cidr": dashboard_cidr,
        "parameters": parameters,
        "outputs": outputs,
        "next_steps": [
            "Wait ~2-5 minutes after the stack completes for first-boot package installation.",
            "Use outputs.FirstBootLogCommand over SSH to confirm installation finished.",
            "Use outputs.TokenCommand to read the generated API token, then paste it into the dashboard unlock screen.",
            "For the extension: either start outputs.SshTunnelCommand and use http://127.0.0.1:8765, or use outputs.DashboardUrl when --dashboard-cidr was set.",
        ],
    }
    print(json.dumps(result, indent=2))


# --------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deploy.py",
        description="Optional AWS deployment for ContextBridge (local-only use needs none of this).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--region", default=None, help="AWS region (default: AWS_REGION/AWS_DEFAULT_REGION or us-east-1)")
    common.add_argument("--dry-run", action="store_true", help="show intended AWS actions without calling AWS")

    p_plan = sub.add_parser("plan", parents=[common], help="offline deployment plan, cost notes and commands")
    p_plan.add_argument("--bucket", default=None)
    p_plan.add_argument("--stack-name", default=DEFAULT_STACK)
    p_plan.add_argument("--prefix", default=DEFAULT_PREFIX)
    p_plan.add_argument("--artifact-key", default=DEFAULT_ARTIFACT_KEY)
    p_plan.add_argument("--bundle-output", default=None)
    p_plan.add_argument("--instance-type", default=DEFAULT_INSTANCE_TYPE, choices=INSTANCE_TYPES)
    p_plan.add_argument("--embedder", default=DEFAULT_EMBEDDER, choices=EMBEDDERS)
    p_plan.add_argument("--key-name", default=DEFAULT_KEY)
    p_plan.add_argument("--key-dir", default=None)
    p_plan.add_argument("--ssh-cidr", default=None)
    p_plan.add_argument("--dashboard-cidr", default="")
    p_plan.add_argument("--json", action="store_true", help="print the plan as JSON")
    p_plan.set_defaults(func=cmd_plan)

    p_bundle = sub.add_parser("bundle", help="build the application deployment tarball locally")
    p_bundle.add_argument("--output", default=None, help=f"output path (default: {DEFAULT_BUNDLE})")
    p_bundle.set_defaults(func=cmd_bundle)

    p_bucket = sub.add_parser("bucket", parents=[common], help="create/configure the private S3 bucket")
    p_bucket.add_argument("--bucket", default=None, help="bucket name (default: contextbridge-<account-id>-<region>)")
    p_bucket.set_defaults(func=cmd_bucket)

    p_stack = sub.add_parser("stack", parents=[common], help="bundle, upload and deploy the CloudFormation stack")
    p_stack.add_argument("--bucket", default=None, help="bucket name (default: contextbridge-<account-id>-<region>)")
    p_stack.add_argument("--stack-name", default=DEFAULT_STACK)
    p_stack.add_argument("--prefix", default=DEFAULT_PREFIX)
    p_stack.add_argument("--artifact-key", default=DEFAULT_ARTIFACT_KEY)
    p_stack.add_argument("--bundle-output", default=None)
    p_stack.add_argument("--instance-type", default=DEFAULT_INSTANCE_TYPE, choices=INSTANCE_TYPES)
    p_stack.add_argument("--embedder", default=DEFAULT_EMBEDDER, choices=EMBEDDERS)
    p_stack.add_argument("--key-name", default=DEFAULT_KEY)
    p_stack.add_argument("--key-dir", default=None)
    p_stack.add_argument("--ssh-cidr", default=None, help="CIDR allowed to SSH; auto-detected when omitted")
    p_stack.add_argument("--dashboard-cidr", default="", help="optional CIDR allowed to reach port 8765")
    p_stack.add_argument("--no-wait", action="store_true", help="return after create/update starts")
    p_stack.set_defaults(func=cmd_stack)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
        return 0
    except (RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # boto errors etc: keep CLI output readable
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
