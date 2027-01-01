"""只为隔离验收初始化本地 QBFT 链、合约、临时签名钱包与双向 TLS 身份。"""

import datetime as dt
import hashlib
import ipaddress
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from eth_abi import encode
from eth_account import Account
from eth_utils import keccak
from live_stack import ROOT, available_port

IMAGE = "hyperledger/besu:24.12.2"


def cert(directory, role, password):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mvm-test-" + role)])
    now = dt.datetime.now(dt.timezone.utc)
    usage = ExtendedKeyUsageOID.SERVER_AUTH if role == "signer" else ExtendedKeyUsageOID.CLIENT_AUTH
    leaf = (
        x509.CertificateBuilder()
        .issuer_name(name)
        .subject_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=2))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False
        )
        .add_extension(x509.ExtendedKeyUsage([usage]), True)
        .sign(key, hashes.SHA256())
    )
    path = directory / (role + ".pfx")
    path.write_bytes(
        pkcs12.serialize_key_and_certificates(
            role.encode(), key, leaf, None, serialization.BestAvailableEncryption(password.encode())
        )
    )
    return str(path), leaf.fingerprint(hashes.SHA256()).hex()


def docker_test_user():
    # Linux 以当前测试身份生成文件，避免留下只有 root 能清理的临时目录。
    if sys.platform == "linux":
        return ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    return []


class Chain:
    def __init__(self, stack):
        self.stack = stack
        self.directory = stack.temp / "chain"
        self.directory.mkdir()
        self.rpc_url = "http://127.0.0.1:" + str(available_port())
        self.node = stack.project + "-chain"
        self.signer = None

    def rpc(self, method, *args):
        data = json.dumps(dict(jsonrpc="2.0", id=1, method=method, params=args)).encode()
        request = urllib.request.Request(self.rpc_url, data, {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.load(response)
        if "error" in payload:
            raise RuntimeError((method, payload["error"].get("code")))
        return payload["result"]

    def start(self):
        directory = self.directory
        cfg = ROOT / "infra/docker/besu/dev-qbft-config.json"
        subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                *docker_test_user(),
                "--hostname",
                "localhost",
                "--entrypoint",
                "/opt/besu/bin/besu",
                "-v",
                f"{directory}:/gen",
                "-v",
                f"{cfg}:/dev-config.json:ro",
                IMAGE,
                "operator",
                "generate-blockchain-config",
                "--config-file=/dev-config.json",
                "--to=/gen/root",
                "--private-key-file-name=key",
            ],
            stdout=subprocess.DEVNULL,
            check=True,
            timeout=90,
        )
        root = directory / "root"
        key = next((root / "keys").glob("*/key"))
        node_url = self.rpc_url.split(":")[-1]
        subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--rm",
                "--name",
                self.node,
                "--entrypoint",
                "/opt/besu/bin/besu",
                "-v",
                f"{root / 'genesis.json'}:/config/genesis.json:ro",
                "-v",
                f"{key}:/config/key:ro",
                "-v",
                f"{ROOT / 'infra/docker/besu/check-rpc.sh'}:/probes/check-rpc.sh:ro",
                "-p",
                f"127.0.0.1:{node_url}:8545",
                "-e",
                "JAVA_OPTS=-Xms128m -Xmx640m",
                IMAGE,
                "--genesis-file=/config/genesis.json",
                "--node-private-key-file=/config/key",
                "--data-path=/var/lib/besu",
                "--rpc-http-enabled=true",
                "--rpc-http-host=0.0.0.0",
                "--rpc-http-api=ETH,NET,WEB3,QBFT,TXPOOL",
                "--host-allowlist=*",
                "--min-gas-price=0",
                "--nat-method=NONE",
                "--discovery-enabled=false",
                "--sync-mode=FULL",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            timeout=90,
        )
        self.stack.callback(self.stop_node)
        end = time.monotonic() + 75
        while True:
            try:
                if int(self.rpc("eth_blockNumber"), 16) > 0:
                    break
            except (OSError, urllib.error.URLError, RuntimeError):
                pass
            if time.monotonic() > end or not self.running():
                raise RuntimeError("本地链未出块")
            time.sleep(1)
        subprocess.run(
            ["docker", "exec", self.node, "bash", "/probes/check-rpc.sh"], timeout=10, check=True
        )
        self.deploy()

    def running(self):
        r = subprocess.run(
            ["docker", "inspect", "--format", "{{.State.Running}}", self.node],
            capture_output=True,
            text=True,
        )
        return r.stdout.strip() == "true"

    def stop_node(self):
        if self.running():
            subprocess.run(
                ["docker", "stop", "--time", "5", self.node],
                check=True,
                timeout=25,
                stdout=subprocess.DEVNULL,
            )

    def deploy(self):
        publisher = Account.create()
        password = secrets.token_hex(32)
        wallet = self.directory / "test-wallet.json"
        wallet.write_text(
            json.dumps(Account.encrypt(publisher.key, password, kdf="pbkdf2")), encoding="utf8"
        )
        # 本轮产物和增量缓存跟随临时实验目录，不写入来源检出或复用其他轮次的部署字节。
        output = self.stack.temp / "contracts-out"
        subprocess.run(
            [
                "forge",
                "build",
                "--offline",
                "--quiet",
                "--out",
                str(output),
                "--cache-path",
                str(self.stack.temp / "contracts-cache"),
            ],
            cwd=ROOT / "packages/contracts",
            check=True,
        )
        product = output / "AnchorRegistry.sol/AnchorRegistry.json"
        code = bytes.fromhex(
            json.loads(product.read_text(encoding="utf8"))["bytecode"]["object"][2:]
        )
        chain_id = int(self.rpc("eth_chainId"), 16)
        assert chain_id in (133701, 133704) and self.rpc("net_version") == str(chain_id)
        deployment = Account.create().sign_transaction(
            dict(
                chainId=chain_id,
                nonce=0,
                gas=6000000,
                gasPrice=0,
                value=0,
                data=code + encode(["address[]"], [[publisher.address]]),
            )
        )
        tx = self.rpc("eth_sendRawTransaction", "0x" + deployment.raw_transaction.hex())
        end = time.monotonic() + 30
        while not (receipt := self.rpc("eth_getTransactionReceipt", tx)):
            if time.monotonic() > end:
                raise RuntimeError("部署回执超时")
            time.sleep(0.5)
        assert receipt["status"] == "0x1"
        address = receipt["contractAddress"].lower()
        height = int(receipt["blockNumber"], 16)
        assert self.rpc("eth_getBlockByNumber", hex(height), False)["hash"] == receipt["blockHash"]
        runtime = bytes.fromhex(self.rpc("eth_getCode", address, "latest")[2:])
        assert runtime
        trust = dict(
            schema_version="1.0",
            chain_id=str(chain_id),
            network_id=str(chain_id),
            genesis_block_hash=self.rpc("eth_getBlockByNumber", "0x0", False)["hash"],
            contract_address=address,
            contract_code_sha256=hashlib.sha256(runtime).hexdigest(),
            deployment_block=height,
            checkpoint_block=height,
            checkpoint_hash=receipt["blockHash"],
            consensus="QBFT",
            validators=self.rpc("qbft_getValidatorsByBlockNumber", "latest"),
            publishers=[
                dict(
                    address=publisher.address.lower(),
                    key_id="test-1",
                    from_block=height,
                    through_block=None,
                )
            ],
        )
        trust_path = self.directory / "trust-root.json"
        trust_path.write_text(json.dumps(trust), encoding="utf8")
        pin = hashlib.sha256(trust_path.read_bytes()).hexdigest()
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                "docs/contracts/check_configuration.py",
                str(trust_path),
                "--expected-sha256",
                pin,
            ],
            cwd=ROOT,
            check=True,
        )
        self.address = address
        self.trust = trust
        self.common = {
            "Chain__RpcUrl": self.rpc_url,
            "Chain__TrustRootPath": str(trust_path),
            "Chain__TrustRootSha256": pin,
            "Chain__KeyId": "test-1",
            "Chain__ProfilePath": str(ROOT / "docs/contracts/contract-profile.json"),
        }
        self.stack.stop_api()
        self.stack.appenv.update(self.common)
        self.stack.start_api()
        p1, p2 = secrets.token_hex(24), secrets.token_hex(24)
        server, sp = cert(self.directory, "signer", p1)
        client, cp = cert(self.directory, "worker", p2)
        port = available_port()
        self.signer_url = f"https://127.0.0.1:{port}"
        self.worker_settings = dict(
            Signer__Url=self.signer_url,
            Signer__ClientCertificate=client,
            Signer__CertificatePassword=p2,
            Signer__ServerPin=sp,
        )
        role_token = secrets.token_hex(24)
        from psycopg import sql

        self.stack.db.execute(
            sql.SQL("CREATE ROLE mvm_signer LOGIN PASSWORD {}").format(sql.Literal(role_token))
        )
        self.stack.db.execute("""GRANT CONNECT ON DATABASE mvm TO mvm_signer;
          GRANT USAGE ON SCHEMA mvm TO mvm_signer;
          GRANT SELECT ON chain_anchors,chain_transactions,release_requests,
          release_records TO mvm_signer;""")
        self.signer_settings = dict(
            self.common,
            Signer__Port=str(port),
            Signer__Certificate=server,
            Signer__CertificatePassword=p1,
            Signer__ClientPin=cp,
            Signer__KeyStore=str(wallet),
            Signer__KeyPassword=password,
            Signer__Journal=str(self.directory / "signer.sqlite"),
            Signer__SealKey=secrets.token_hex(32),
            Signer__SchemaPath=str(ROOT / "docs/contracts/signer-sqlite-schema.sql"),
            Signer__ReadConnection=f"Host=127.0.0.1;Port={self.stack.pg};Database=mvm;Username=mvm_signer;"
            f"Search Path=mvm,pg_catalog;Password={role_token}",
        )
        self.stack.callback(self.stop_signer)
        print(
            f"本地 QBFT 链 {chain_id}，部署区块 {height}，验证者 {len(trust['validators'])}",
            flush=True,
        )

    def start_signer(self):
        env = {
            k: v
            for k, v in self.stack.appenv.items()
            if not k.startswith(
                ("Storage__", "Database__", "Signer__", "Chain__", "ASPNETCORE_URLS")
            )
        }
        self.signer = subprocess.Popen(
            ["dotnet", "bin/Release/net10.0/MedProvenance.Signer.dll"],
            cwd=ROOT / "src/MedProvenance.Signer",
            env={**env, **self.signer_settings},
        )
        server = pkcs12.load_key_and_certificates(
            Path(self.signer_settings["Signer__Certificate"]).read_bytes(),
            self.signer_settings["Signer__CertificatePassword"].encode(),
        )[1]
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(
            cadata=server.public_bytes(serialization.Encoding.PEM).decode()
        )
        key, client, _ = pkcs12.load_key_and_certificates(
            Path(self.worker_settings["Signer__ClientCertificate"]).read_bytes(),
            self.worker_settings["Signer__CertificatePassword"].encode(),
        )
        cert_file = self.directory / "worker.pem"
        cert_file.write_bytes(
            client.public_bytes(serialization.Encoding.PEM)
            + key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.BestAvailableEncryption(
                    self.worker_settings["Signer__CertificatePassword"].encode()
                ),
            )
        )
        context.load_cert_chain(
            cert_file, password=self.worker_settings["Signer__CertificatePassword"]
        )
        end = time.monotonic() + 25
        while self.signer.poll() is None and time.monotonic() < end:
            try:
                with urllib.request.urlopen(
                    self.signer_url + "/healthz", context=context, timeout=3
                ) as res:
                    assert json.load(res)["signingEnabled"]
                    break
            except OSError as exc:
                reason = type(exc).__name__ + " " + str(getattr(exc, "reason", ""))
                time.sleep(0.25)
        else:
            raise AssertionError(("签名服务未就绪", self.signer.poll(), locals().get("reason")))
        no_cert = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        no_cert.load_verify_locations(
            cadata=server.public_bytes(serialization.Encoding.PEM).decode()
        )
        try:
            urllib.request.urlopen(self.signer_url + "/healthz", context=no_cert, timeout=3)
            raise AssertionError("未持有客户端证书的连接不应通过")
        except OSError:
            pass
        return context

    def stop_signer(self):
        if self.signer is not None:
            self.signer.terminate()
            self.signer.wait(timeout=15)
            self.signer = None

    def event_count(self, dataset, commit):
        signature = (
            b"VersionAnchored(bytes32,bytes32,bytes32,bytes32,bytes32,"
            b"uint64,address,uint16,uint16,bytes32)"
        )
        topics = ["0x" + keccak(signature).hex()] + [
            "0x" + v.replace("-", "").zfill(64) for v in (dataset, commit)
        ]
        return len(
            self.rpc(
                "eth_getLogs",
                dict(address=self.address, fromBlock="0x0", toBlock="latest", topics=topics),
            )
        )
