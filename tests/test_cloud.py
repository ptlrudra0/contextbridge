"""Cloud-side tests that run offline: Bedrock embedder, AWS deploy helper, and
CloudFormation template sanity checks.

These tests prove the local code paths and the template's structure. They do
not prove a live AWS deployment: no AWS account or credentials are used here.
See docs/AWS_DEPLOYMENT.md for the exact live steps and caveats.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY_DIR = ROOT / "deploy" / "aws"
DEPLOY_SCRIPT = DEPLOY_DIR / "deploy.py"
TEMPLATE = DEPLOY_DIR / "cloudformation.yaml"
sys.path.insert(0, str(ROOT))

from contextbridge.embeddings import BedrockEmbedder, HashEmbedder, load_embedder  # noqa: E402


class _FakeBody:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw


class _FakeBedrockClient:
    def __init__(self, responses) -> None:
        self.responses = responses
        self.calls: list[dict] = []

    def invoke_model(self, **kwargs):
        body = json.loads(kwargs["body"].decode("utf-8"))
        self.calls.append({"kwargs": kwargs, "body": body})
        response = self.responses(body) if callable(self.responses) else self.responses
        if len(self.calls) > 1 and isinstance(self.responses, list):
            response = self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]
        return {"body": _FakeBody(response)}


class TestBedrockEmbedder(unittest.TestCase):
    def test_titan_v2_request_shape_and_embedding(self) -> None:
        fake = _FakeBedrockClient({"embedding": [0.1, 0.2, 0.3]})
        with mock.patch.dict(
            os.environ,
            {"CONTEXTBRIDGE_BEDROCK_MODEL": "", "CONTEXTBRIDGE_BEDROCK_DIM": ""},
            clear=False,
        ):
            embedder = BedrockEmbedder(client=fake)
        self.assertEqual(embedder.name, "bedrock:amazon.titan-embed-text-v2:0")
        self.assertEqual(embedder.dim, 3)
        # Constructor probes the dimension with one tiny request.
        self.assertEqual(len(fake.calls), 1)
        probe = fake.calls[0]
        self.assertEqual(probe["kwargs"]["modelId"], "amazon.titan-embed-text-v2:0")
        self.assertEqual(probe["body"]["inputText"], "probe")
        self.assertTrue(probe["body"]["normalize"])
        self.assertNotIn("dimensions", probe["body"])

        vectors = embedder.embed(["hello", "world"])
        self.assertEqual(vectors, [[0.1, 0.2, 0.3], [0.1, 0.2, 0.3]])
        self.assertEqual(fake.calls[1]["body"]["inputText"], "hello")
        self.assertEqual(fake.calls[2]["body"]["inputText"], "world")
        self.assertEqual(fake.calls[1]["kwargs"]["contentType"], "application/json")

    def test_env_overrides_model_region_and_dimensions(self) -> None:
        fake = _FakeBedrockClient({"embedding": [1.0, 2.0, 3.0, 4.0]})
        with mock.patch.dict(
            os.environ,
            {
                "CONTEXTBRIDGE_BEDROCK_MODEL": "amazon.titan-embed-text-v2:0",
                "CONTEXTBRIDGE_BEDROCK_REGION": "eu-west-1",
                "CONTEXTBRIDGE_BEDROCK_DIM": "512",
            },
            clear=False,
        ):
            embedder = BedrockEmbedder(client=fake)
        self.assertEqual(embedder.region, "eu-west-1")
        self.assertEqual(embedder.dim, 4)
        self.assertEqual(fake.calls[0]["body"]["dimensions"], 512)
        self.assertEqual(fake.calls[0]["body"]["normalize"], True)

    def test_cohere_embedding_response(self) -> None:
        fake = _FakeBedrockClient({"embeddings": [[0.5, 0.25, 0.75]]})
        embedder = BedrockEmbedder(model_id="cohere.embed-english-v3", client=fake)
        self.assertEqual(embedder.name, "bedrock:cohere.embed-english-v3")
        self.assertEqual(embedder.dim, 3)
        self.assertEqual(embedder.embed(["text"])[0], [0.5, 0.25, 0.75])
        body = fake.calls[0]["body"]
        self.assertEqual(body["texts"], ["probe"])
        self.assertEqual(body["input_type"], "search_document")
        self.assertEqual(body["truncate"], "END")
        self.assertNotIn("inputText", body)

    def test_empty_embedding_raises(self) -> None:
        fake = _FakeBedrockClient({"embedding": []})
        with self.assertRaises(RuntimeError):
            BedrockEmbedder(client=fake)

    def test_falls_back_to_hash_when_bedrock_unavailable(self) -> None:
        with mock.patch("contextbridge.embeddings.BedrockEmbedder", side_effect=RuntimeError("no aws")):
            embedder = load_embedder("bedrock")
        self.assertIsInstance(embedder, HashEmbedder)
        sentinel = object()
        with mock.patch("contextbridge.embeddings.BedrockEmbedder", return_value=sentinel) as ctor:
            with mock.patch.dict(os.environ, {"CONTEXTBRIDGE_EMBEDDER": "bedrock"}, clear=False):
                self.assertIs(load_embedder(), sentinel)
        ctor.assert_called_once_with()


class _CfnLoader(yaml.SafeLoader):
    pass


def _construct_cfn(loader: _CfnLoader, tag_suffix: str, node: yaml.Node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    return {tag_suffix: value}


_CfnLoader.add_multi_constructor("!", _construct_cfn)


class TestDeployScript(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_deploy(self, *args: str) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        for key in (
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "AWS_PROFILE",
            "AWS_DEFAULT_PROFILE",
            "AWS_REGION",
            "AWS_DEFAULT_REGION",
        ):
            env.pop(key, None)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(DEPLOY_SCRIPT), *args],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )

    def ok_json(self, *args: str) -> dict:
        proc = self.run_deploy(*args)
        self.assertEqual(proc.returncode, 0, f"{args}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_plan_is_offline_and_honest_about_costs(self) -> None:
        text_proc = self.run_deploy("plan", "--region", "us-east-1")
        self.assertEqual(text_proc.returncode, 0, text_proc.stderr)
        self.assertIn("offline", text_proc.stdout.lower())
        self.assertIn("Free Tier", text_proc.stdout)
        self.assertIn("t4g.micro", text_proc.stdout)
        self.assertIn("SSH tunnel", text_proc.stdout)
        self.assertIn("delete-stack", text_proc.stdout)

        plan = self.ok_json("plan", "--region", "us-east-1", "--json")
        self.assertTrue(plan["offline"])
        self.assertEqual(plan["instance_type"], "t4g.micro")
        self.assertEqual(plan["embedder"], "auto")
        self.assertTrue(plan["bucket_is_placeholder"])
        self.assertIn("<account-id>", plan["bucket"])
        self.assertEqual(plan["dashboard_access"], "SSH tunnel only (no direct dashboard ingress)")
        self.assertTrue(any("Free Tier" in note for note in plan["cost_notes"]))
        self.assertTrue(any("t4g.micro" in note for note in plan["cost_notes"]))
        self.assertTrue(any("Budget" in note for note in plan["cost_notes"]))
        self.assertTrue(any("UserData" in note for note in plan["notes"]))
        self.assertTrue(Path(plan["template"]).is_file())
        self.assertEqual(len([c for c in plan["commands"] if not c.startswith("#")]), 3)
        self.assertTrue(any("delete-stack" in c for c in plan["commands"]))

        configured = self.ok_json(
            "plan",
            "--json",
            "--region",
            "eu-west-1",
            "--bucket",
            "my-contextbridge-bucket",
            "--ssh-cidr",
            "203.0.113.10/32",
            "--dashboard-cidr",
            "203.0.113.0/24",
            "--embedder",
            "hash",
            "--stack-name",
            "cb-demo",
        )
        self.assertFalse(configured["bucket_is_placeholder"])
        self.assertEqual(configured["bucket"], "my-contextbridge-bucket")
        self.assertEqual(configured["embedder"], "hash")
        self.assertEqual(configured["dashboard_access"], "direct port 8765 from 203.0.113.0/24")
        self.assertIn("--dashboard-cidr 203.0.113.0/24", configured["commands"][2])
        self.assertIn("--stack-name cb-demo", configured["commands"][2])

    def test_bundle_is_deterministic_and_self_contained(self) -> None:
        out1 = self.tmp_path / "one.tar.gz"
        out2 = self.tmp_path / "two.tar.gz"
        first = self.ok_json("bundle", "--output", str(out1))
        second = self.ok_json("bundle", "--output", str(out2))
        self.assertEqual(first["action"], "bundle")
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertEqual(first["bytes"], second["bytes"])
        self.assertEqual(first["file_count"], second["file_count"])
        self.assertGreater(first["file_count"], 10)
        self.assertTrue(out1.is_file())

        with tarfile.open(out1, "r:gz") as tar:
            names = tar.getnames()
            self.assertIn("app/pyproject.toml", names)
            self.assertIn("app/contextbridge/db.py", names)
            self.assertIn("app/contextbridge/server.py", names)
            self.assertIn("app/contextbridge/embeddings.py", names)
            self.assertIn("app/contextbridge/static/app.js", names)
            self.assertIn("app/contextbridge/static/app.html", names)
            self.assertFalse(any("__pycache__" in name or name.endswith(".pyc") for name in names))
            self.assertTrue(all(name.startswith("app/") for name in names))
            pyproject = tar.extractfile("app/pyproject.toml").read().decode("utf-8")
            self.assertIn('aws = ["boto3>=1.28"]', pyproject)
            for member in tar.getmembers():
                self.assertEqual(member.mtime, 0)
                self.assertEqual(member.uid, 0)

    def test_bucket_dry_run_needs_no_credentials(self) -> None:
        proc = self.ok_json("bucket", "--dry-run", "--region", "ap-south-1")
        self.assertTrue(proc["action"] == "bucket" and proc["dry_run"])
        self.assertEqual(proc["bucket"], "contextbridge-<account-id>-ap-south-1")
        self.assertTrue(proc["bucket_is_placeholder"])
        self.assertTrue(any("create" in step for step in proc["steps"]))

        named = self.ok_json("bucket", "--dry-run", "--bucket", "my-cb-bucket-123")
        self.assertEqual(named["bucket"], "my-cb-bucket-123")
        self.assertFalse(named["bucket_is_placeholder"])

    def test_stack_dry_run_builds_parameters_and_matches_template(self) -> None:
        dry = self.ok_json(
            "stack",
            "--dry-run",
            "--region",
            "us-east-1",
            "--bucket",
            "my-cb-bucket-123",
            "--ssh-cidr",
            "203.0.113.10/32",
            "--dashboard-cidr",
            "203.0.113.0/24",
            "--embedder",
            "bedrock",
            "--instance-type",
            "t4g.small",
            "--stack-name",
            "cb-test",
            "--bundle-output",
            str(self.tmp_path / "bundle.tar.gz"),
            "--key-dir",
            str(self.tmp_path),
        )
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["stack_name"], "cb-test")
        self.assertEqual(dry["bucket"], "my-cb-bucket-123")
        self.assertFalse(dry["bucket_is_placeholder"])
        self.assertTrue(Path(dry["template"]).is_file())
        self.assertFalse(Path(dry["bundle_path"]).exists())  # dry run never writes the bundle
        params = {p["ParameterKey"]: p["ParameterValue"] for p in dry["parameters"]}
        self.assertEqual(params["ArtifactBucket"], "my-cb-bucket-123")
        self.assertEqual(params["ArtifactKey"], "contextbridge/deploy/contextbridge-app.tar.gz")
        self.assertEqual(params["SyncPrefix"], "contextbridge")
        self.assertEqual(params["InstanceType"], "t4g.small")
        self.assertEqual(params["KeyName"], "contextbridge-key")
        self.assertEqual(params["SshCidr"], "203.0.113.10/32")
        self.assertEqual(params["DashboardCidr"], "203.0.113.0/24")
        self.assertEqual(params["Embedder"], "bedrock")
        self.assertEqual(dry["key_file"], str(self.tmp_path / "contextbridge-key.pem"))
        self.assertTrue(any("upload" in step for step in dry["steps"]))
        self.assertTrue(any("CloudFormation" in step for step in dry["steps"]))

        template = yaml.load(TEMPLATE.read_text(encoding="utf-8"), Loader=_CfnLoader)
        self.assertEqual(set(params), set(template["Parameters"]))

        placeholder = self.ok_json("stack", "--dry-run")
        self.assertTrue(placeholder["bucket_is_placeholder"])
        p2 = {p["ParameterKey"]: p["ParameterValue"] for p in placeholder["parameters"]}
        self.assertEqual(p2["SshCidr"], "<auto-detected-public-ip>/32")
        self.assertEqual(p2["DashboardCidr"], "")

    def test_invalid_inputs_exit_2_with_clear_error(self) -> None:
        cases = [
            ("stack", "--dry-run", "--ssh-cidr", "not-a-cidr"),
            ("stack", "--dry-run", "--dashboard-cidr", "999.1.1.0/24"),
            ("stack", "--dry-run", "--bucket", "Bad_Bucket_Name"),
            ("plan", "--bucket", "UPPER"),
            ("plan", "--instance-type", "m5.large"),
            ("stack", "--dry-run", "--embedder", "magic"),
        ]
        for args in cases:
            proc = self.run_deploy(*args)
            self.assertEqual(proc.returncode, 2, f"{args}: {proc.stdout} {proc.stderr}")
            self.assertIn("error:", proc.stderr)
            self.assertEqual(proc.stdout.strip(), "")


class TestCloudFormationTemplate(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text = TEMPLATE.read_text(encoding="utf-8")
        cls.template = yaml.load(cls.text, Loader=_CfnLoader)

    def test_parameters_and_conditions(self) -> None:
        t = self.template
        params = t["Parameters"]
        self.assertEqual(params["ArtifactBucket"]["Type"], "String")
        self.assertNotIn("Default", params["ArtifactBucket"])
        self.assertEqual(params["InstanceType"]["Default"], "t4g.micro")
        self.assertEqual(params["InstanceType"]["AllowedValues"], ["t4g.micro", "t4g.small", "t4g.medium"])
        self.assertEqual(params["DashboardCidr"]["Default"], "")
        self.assertEqual(params["SshCidr"]["Default"], "0.0.0.0/0")
        self.assertEqual(params["Embedder"]["Default"], "auto")
        self.assertEqual(params["Embedder"]["AllowedValues"], ["auto", "model2vec", "hash", "bedrock"])
        self.assertEqual(params["KeyName"]["Type"], "AWS::EC2::KeyPair::KeyName")
        self.assertIn("HasDashboardCidr", t["Conditions"])

    def test_network_and_security_group_are_ssh_only_by_default(self) -> None:
        resources = self.template["Resources"]
        for name in (
            "Vpc",
            "InternetGateway",
            "PublicSubnet",
            "PublicRouteTable",
            "WebSecurityGroup",
            "InstanceRole",
            "InstanceProfile",
            "Instance",
        ):
            self.assertIn(name, resources)
        sg = resources["WebSecurityGroup"]["Properties"]
        ingress = sg["SecurityGroupIngress"]
        self.assertEqual(len(ingress), 1)
        self.assertEqual(ingress[0]["FromPort"], 22)
        self.assertEqual(ingress[0]["ToPort"], 22)
        self.assertEqual(ingress[0]["CidrIp"], {"Ref": "SshCidr"})

        dash = resources["DashboardIngress"]
        self.assertEqual(dash["Condition"], "HasDashboardCidr")
        props = dash["Properties"]
        self.assertEqual(props["FromPort"], 8765)
        self.assertEqual(props["ToPort"], 8765)
        self.assertEqual(props["CidrIp"], {"Ref": "DashboardCidr"})
        self.assertEqual(props["GroupId"], {"Ref": "WebSecurityGroup"})
        # No load balancer, NAT or database resources.
        types = {r["Type"] for r in resources.values()}
        self.assertNotIn("AWS::EC2::NatGateway", types)
        self.assertNotIn("AWS::RDS::DBInstance", types)
        self.assertNotIn("AWS::ElasticLoadBalancingV2::LoadBalancer", types)

    def test_iam_allows_artifact_sync_and_optional_bedrock_only(self) -> None:
        role = self.template["Resources"]["InstanceRole"]["Properties"]
        statements = role["Policies"][0]["PolicyDocument"]["Statement"]
        actions = {action for st in statements for action in (st["Action"] if isinstance(st["Action"], list) else [st["Action"]])}
        self.assertEqual(
            actions,
            {"s3:GetObject", "s3:PutObject", "s3:ListBucket", "bedrock:InvokeModel"},
        )
        self.assertNotIn("s3:*", actions)
        self.assertNotIn("iam:*", actions)
        by_sid = {st["Sid"]: st for st in statements}
        self.assertIn("ArtifactKey", json.dumps(by_sid["ReadDeployArtifact"]))
        self.assertIn("SyncPrefix", json.dumps(by_sid["SnapshotSync"]))
        self.assertEqual(by_sid["SnapshotSync"]["Resource"], {
            "Sub": "arn:${AWS::Partition}:s3:::${ArtifactBucket}/${SyncPrefix}/*"
        })
        self.assertEqual(by_sid["OptionalBedrockEmbeddings"]["Resource"], {
            "Sub": "arn:${AWS::Partition}:bedrock:${AWS::Region}::foundation-model/*"
        })

    def test_instance_uses_arm64_ubuntu_ssm_ami_and_hardened_first_boot(self) -> None:
        instance = self.template["Resources"]["Instance"]["Properties"]
        self.assertEqual(instance["InstanceType"], {"Ref": "InstanceType"})
        self.assertEqual(instance["KeyName"], {"Ref": "KeyName"})
        self.assertIn("ubuntu/server/22.04/stable/current/arm64", instance["ImageId"])
        self.assertIn("resolve:ssm:", instance["ImageId"])
        self.assertEqual(instance["IamInstanceProfile"], {"Ref": "InstanceProfile"})
        self.assertIn("InstanceProfile", self.template["Resources"]["Instance"]["DependsOn"])
        ebs = instance["BlockDeviceMappings"][0]["Ebs"]
        self.assertEqual(ebs["VolumeSize"], 20)
        self.assertEqual(ebs["VolumeType"], "gp3")
        self.assertTrue(ebs["Encrypted"])

        user_data = instance["UserData"]["Fn::Base64"]["Sub"]
        for needle in (
            "python3-boto3",
            "download_file",
            "${ArtifactBucket}",
            "${ArtifactKey}",
            'pip install --no-cache-dir "/opt/contextbridge/app[aws]"',
            "secrets.token_urlsafe(32)",
            "/etc/contextbridge.env",
            "chmod 600 /etc/contextbridge.env",
            "CONTEXTBRIDGE_API_TOKEN=$TOKEN",
            "CONTEXTBRIDGE_DB=/var/lib/contextbridge/contextbridge.db",
            "CONTEXTBRIDGE_S3_BUCKET=${ArtifactBucket}",
            "CONTEXTBRIDGE_S3_PREFIX=${SyncPrefix}",
            "CONTEXTBRIDGE_EMBEDDER=${Embedder}",
            "User=ubuntu",
            "EnvironmentFile=/etc/contextbridge.env",
            "contextbridge serve --host 0.0.0.0 --port 8765",
            "systemctl enable --now contextbridge",
        ):
            self.assertIn(needle, user_data)
        # No literal credentials or placeholder tokens in the template.
        self.assertNotIn("AKIA", self.text)
        self.assertNotIn("aws_secret_access_key", self.text.lower())
        self.assertNotIn("REPLACE_ME", self.text)

    def test_outputs_give_the_operator_next_steps(self) -> None:
        outputs = self.template["Outputs"]
        for key in (
            "InstanceId",
            "PublicIp",
            "PublicDnsName",
            "DashboardUrl",
            "SshCommand",
            "SshTunnelCommand",
            "TokenCommand",
            "FirstBootLogCommand",
            "SyncBucket",
            "SyncPrefix",
        ):
            self.assertIn(key, outputs)
        self.assertIn("8765:127.0.0.1:8765", outputs["SshTunnelCommand"]["Value"]["Sub"])
        self.assertIn("CONTEXTBRIDGE_API_TOKEN", outputs["TokenCommand"]["Value"]["Sub"])
        self.assertIn("contextbridge-userdata.log", outputs["FirstBootLogCommand"]["Value"]["Sub"])
        self.assertIn("${KeyName}.pem", outputs["SshCommand"]["Value"]["Sub"])


if __name__ == "__main__":
    unittest.main()
