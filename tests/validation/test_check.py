"""验证 CI 计划和结果归集，故障场景必须无法获得通过状态。"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/scripts"))
import check  # noqa: E402
from check_plan import BASE, BY_NAME, CASES, MANUAL, ROOT, selection  # noqa: E402


def names(profile, paths):
    return {case.name for case in selection(profile, paths)}


def test_inventory_and_coverage():
    assert len(BY_NAME) == len(CASES)
    drivers = {p.stem.removeprefix("run_") for p in (ROOT / check.LIVE).glob("run_*.py")}
    # 研究复演需要额外的镜像、归档和受控工作目录，按独立手册验收。
    assert {item.driver for item in CASES if item.driver} | {"research"} == drivers
    assert names("full", set()) == names("release", set()) == set(BY_NAME)
    assert names("full", set()) - names("nightly", set()) == {"scale", "four_nodes"}
    assert not {"scale", "four_nodes"} & names("pr", None)
    assert {case.group for case in selection("pr", {"docs/README.md"})} == set(BASE)
    assert not ({"nonce_recovery", "payload"} & names("quick", None))
    assert "compose" not in names("quick", {"README.md"})
    assert {"acceptance", "portal"} <= names("main", {"README.md"})


@pytest.mark.parametrize(
    "paths",
    [
        None,
        set(),
        {"unknown"},
        {"docs/contracts/openapi.yaml"},
        {"README.md", "src/removed.cs"},
        {".github/workflows/ci.yml"},
        {"apps/web/src/app/staging.tsx"},
        {"src/MedProvenance.Signer/Program.cs"},
    ],
)
def test_business_pr_always_runs_all_five(paths):
    assert {"nonce_recovery", "payload", "series", "units", "retained"} <= names("pr", paths)


def test_changed_layer_adds_related_checks():
    assert "portal" in names("pr", {"apps/web/src/app/styles/display.css"})
    assert "rpc_recovery" in names("pr", {"src/MedProvenance.Signer/Program.cs"})
    assert "volume" in names("pr", {"services/imaging-worker/tests/test_nifti_qc.py"})
    assert "c3_managed" in names("pr", {"packages/sdk-python/src/client.py"})


@pytest.mark.parametrize(
    "problem",
    ["missing", "old", "skip", "cancel", "empty", "extra", "zero", "partial", "duplicate"],
)
def test_gate_rejects_incomplete_results(tmp_path, problem, monkeypatch):
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    ident = {"sha": "new"}
    jobs = {"interaction": ["retained"]}
    data = {
        "identity": ident,
        "group": "interaction",
        "results": [{"name": "retained", "status": "PASS", "checks": 4}],
    }
    report = tmp_path / "interaction.json"
    report.write_text(json.dumps(data), encoding="utf8")
    check.validate_gate(tmp_path, jobs, ident)
    if problem == "missing":
        report.unlink()
    elif problem == "old":
        data["identity"] = {"sha": "old"}
    elif problem in {"skip", "cancel"}:
        data["results"][0]["status"] = problem
    elif problem == "empty":
        data["results"] = []
    elif problem == "extra":
        (tmp_path / "other.json").write_text("{}", encoding="utf8")
    elif problem == "duplicate":
        data["results"] *= 2
    else:
        data["results"][0]["checks"] = 0 if problem == "zero" else 1
    if report.exists():
        report.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError):
        check.validate_gate(tmp_path, jobs, ident)


def test_missing_test_outputs_and_skipped_cases(tmp_path):
    with pytest.raises(ValueError):
        check.check_trx(tmp_path)
    report = tmp_path / "result.xml"
    for case in ["", "<testcase><skipped/></testcase>", "<testcase><failure/></testcase>"]:
        report.write_text(f"<testsuite>{case}</testsuite>", encoding="utf8")
        with pytest.raises(ValueError):
            check.python_count(report)
    with pytest.raises(RuntimeError):
        check.Runner(tmp_path).execute([sys.executable, "-c", "pass"], markers=("required",))


def test_release_requires_matching_evidence(tmp_path):
    with pytest.raises(ValueError):
        check.require_release_evidence(None, "sha")
    index = tmp_path / "manual.json"
    data = dict(sha="sha", reviewer="test", cases={})
    for kind in MANUAL:
        path = tmp_path / kind
        path.write_bytes(kind.encode())
        data["cases"][kind] = dict(
            status="PASS", file=kind, sha256=hashlib.sha256(path.read_bytes()).hexdigest()
        )
    index.write_text(json.dumps(data), encoding="utf8")
    check.require_release_evidence(index, "sha")
    with pytest.raises(ValueError):
        check.require_release_evidence(index, "other")
    path.write_bytes(b"changed")
    with pytest.raises(ValueError):
        check.require_release_evidence(index, "sha")


def test_ci_requires_clean_checkout_and_current_sha(tmp_path, monkeypatch):
    current = {"sha": "current", "run": "1"}
    path = tmp_path / "web.json"
    data = dict(
        identity=current,
        group="web",
        dirty=False,
        results=[dict(name="web", status="PASS", checks=3)],
    )
    path.write_text(json.dumps(data), encoding="utf8")
    planned = {"web": ["web"]}
    monkeypatch.setenv("GITHUB_SHA", "wrong")
    with pytest.raises(ValueError):
        check.validate_gate(tmp_path, planned, current)
    monkeypatch.setenv("GITHUB_SHA", "current")
    check.validate_gate(tmp_path, planned, current)
    path.write_text(json.dumps({**data, "dirty": True}), encoding="utf8")
    with pytest.raises(ValueError):
        check.validate_gate(tmp_path, planned, current)


def test_workflow_keeps_fixed_actions_and_an_independent_gate():
    import re

    import yaml

    workflow = yaml.load(
        (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf8"), Loader=yaml.BaseLoader
    )
    assert workflow["permissions"] == {"contents": "read"}
    assert "pull_request_target" not in workflow["on"]
    assert workflow["on"]["pull_request"] == {"branches": ["main"]}
    assert {"main", "feat/**", "fix/**"} <= set(workflow["on"]["push"]["branches"])
    gate = workflow["jobs"]["gate"]
    assert gate["if"] == "always()" and set(gate["needs"]) == {"plan", "checks"}
    assert "--verify" in gate["steps"][-1]["run"]
    assert "CI gate" in gate["name"] and "pull_request" in gate["name"]
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"])
            if step.get("uses", "").startswith("actions/upload-artifact@"):
                assert "/reports/" in step["with"]["path"] and step["with"]["path"].endswith(
                    ".json"
                )
                assert step["with"]["if-no-files-found"] == "error"


def test_sdk_builds_native_cache_dependency_in_isolation(tmp_path, monkeypatch):
    runner = check.Runner(tmp_path)
    built = []
    monkeypatch.setattr(runner, "build", built.append)
    monkeypatch.setattr(runner, "execute", lambda *args, **kwargs: None)
    runner.run(BY_NAME["sdk"])
    assert built == ["dotnet", "rust"]


def test_explicit_live_profile_preflight_is_required(tmp_path, monkeypatch):
    runner = check.Runner(tmp_path)
    monkeypatch.setattr(check.shutil, "which", lambda name, **kwargs: None)
    with pytest.raises(FileNotFoundError):
        runner.preflight([BY_NAME["payload"]])
