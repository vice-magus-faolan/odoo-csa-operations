"""Cumulative runtime evidence accounting, never a native review authority.

The archived assessment is prior independent evidence, not final-SHA approval.
Native runs and the complete final delta must be rechecked by the named reviewer.
No file, environment variable or caller payload can award external approval here.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ASSESSMENT_COMMIT = "27a1ddc2feb3968ec3c9da5b04e53361607bccb6"
ASSESSMENT_SHA256 = "5b79c212310367f7bcbceae5c5ce4a9664b3dbdbd6b2bbbce2f7e58df4412c38"
ASSESSMENT_PATH = "docs/security/cycle4-assessment-27a1ddc.txt"
CUMULATIVE_IDS = {f"CUM-{number:02d}" for number in range(1, 6)}
EXTERNAL_OWNERS = {
    "CUM-01": "gilfoyle:independent_final_canonical_execution",
    "CUM-02": "gilfoyle:security_findings_and_final_delta_review",
    "CUM-03": "gilfoyle:independent_upgrade_and_runtime_readback",
    "CUM-04": "gilfoyle:native_exact_sha_approval",
}
RECEIPT_NAMES = ("install-six.json", "optional-five.json", "upgrade-tests.json", "upgrade.json",
                 "baseline-fixture.json", "baseline-discovery.json", "member-concurrency.json",
                 "probe-identity.json", "db-identity.json", "runtime-probe.log", "stopped-state.log")
LIMITATIONS = {"farm_activation": False, "customer_outcome_observed": False,
               "operator_production_outcome_observed": False, "published": False,
               "deployed": False, "retained_databases_and_volumes": True,
               "local_delivery_task": "t_23993862"}


def validate_contract(mapping, requirements, baseline):
    """No earlier-stage mask, duplicate ID, empty CUM case or hidden review."""
    if (mapping.get("schema_version") != 1 or mapping.get("baseline") != baseline
            or mapping.get("stage") != "cumulative"):
        raise ValueError("Full canonical verification requires the cumulative contract")
    expected = {item["id"] for item in requirements}
    actual = [item["requirement_id"] for item in mapping["requirements"]]
    if not CUMULATIVE_IDS.issubset(expected) or set(actual) != expected or len(actual) != len(expected):
        raise ValueError("Unmapped or duplicate cumulative/inherited mandatory requirements")
    if mapping.get("external_gates") != EXTERNAL_OWNERS:
        raise ValueError("Missing or self-awarded externally owned cumulative gate")
    for item in mapping["requirements"]:
        if not item["checks"]:
            raise ValueError("Empty requirement mapping")
        if item["requirement_id"] in CUMULATIVE_IDS:
            evidence = {check["id"] for check in item["checks"]}
            if "cumulative-evidence" not in evidence:
                raise ValueError("Missing cumulative evidence command")


def pending_external(head):
    return {key: {"owner": owner, "state": "pending_external", "candidate_commit": head,
                  "authority": "immutable_native_board_runs_not_verifier_payload"}
            for key, owner in EXTERNAL_OWNERS.items()}


def validate_evidence(evidence, head):
    if (evidence.get("candidate_commit") != head
            or evidence.get("external_gates") != pending_external(head)
            or evidence.get("acceptance_passed") is not False):
        raise ValueError("Stale evidence or forged/self-awarded external acceptance")
    security = evidence.get("security_assessment", {})
    expected = {"task_id": "t_039db1dc", "run_id": 103, "assessor": "c1ph3r",
                "reviewed_commit": ASSESSMENT_COMMIT, "packet_sha256": ASSESSMENT_SHA256,
                "blocking_findings": [], "candidate_addons_byte_identical": True,
                "approval_transfers": False}
    if security != expected:
        raise ValueError("Missing/changed independent security assessment evidence")
    if evidence.get("limitations") != LIMITATIONS:
        raise ValueError("Cumulative scope/recovery limits are missing or self-awarded")
    for key in ("source_manifest", "command_receipts", "artifact_receipts", "limitations"):
        if not evidence.get(key):
            raise ValueError(f"Missing cumulative evidence: {key}")


def collect_evidence(root, artifacts, head, commands, run):
    """Read actual immutable source and every current-run command receipt."""
    packet = root / ASSESSMENT_PATH
    if hashlib.sha256(packet.read_bytes()).hexdigest() != ASSESSMENT_SHA256:
        raise ValueError("Independent assessment packet hash mismatch")
    if run("cumulative-head", ["git", "rev-parse", "HEAD"]).strip() != head:
        raise ValueError("Cumulative candidate changed")
    if run("cumulative-clean", ["git", "status", "--porcelain=v1", "--untracked-files=all"]).strip():
        raise ValueError("Cumulative source writer or uncommitted artifact")
    run("security-scope", ["git", "diff", "--exit-code", ASSESSMENT_COMMIT, head, "--", "addons"])
    names = run("cumulative-source", ["git", "ls-files"]).splitlines()
    manifest = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names}
    receipts = {name: hashlib.sha256((artifacts / name).read_bytes()).hexdigest() for name in RECEIPT_NAMES}
    for command in commands:
        path = artifacts / (command["id"] + ".log")
        if command["exit_status"] != 0 or hashlib.sha256(path.read_bytes()).hexdigest() != command["sha256"]:
            raise ValueError("Failed or changed cumulative command receipt")
    evidence = {
        "candidate_commit": head, "source_manifest": manifest,
        "command_receipts": list(commands), "artifact_receipts": receipts,
        "security_assessment": {"task_id": "t_039db1dc", "run_id": 103, "assessor": "c1ph3r",
                                "reviewed_commit": ASSESSMENT_COMMIT, "packet_sha256": ASSESSMENT_SHA256,
                                "blocking_findings": [], "candidate_addons_byte_identical": True,
                                "approval_transfers": False},
        "external_gates": pending_external(head), "acceptance_passed": False,
        "limitations": dict(LIMITATIONS),
    }
    validate_evidence(evidence, head)
    (artifacts / "cumulative-evidence.json").write_text(json.dumps(evidence, indent=2))
    return evidence


def validate_receipts(evidence, root, artifacts):
    if set(evidence["artifact_receipts"]) != set(RECEIPT_NAMES):
        raise ValueError("Missing cumulative install/update/runtime/recovery receipt")
    for name, digest in evidence["artifact_receipts"].items():
        if hashlib.sha256((artifacts / name).read_bytes()).hexdigest() != digest:
            raise ValueError("Changed cumulative runtime artifact")
    for name, digest in evidence["source_manifest"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("Changed or escaping cumulative source manifest")
    for command in evidence["command_receipts"]:
        path = artifacts / (command["id"] + ".log")
        if (path.parent != artifacts or command["exit_status"] != 0
                or hashlib.sha256(path.read_bytes()).hexdigest() != command["sha256"]):
            raise ValueError("Failed/changed/escaping cumulative command receipt")


def main():
    root = Path(__file__).resolve().parents[1]
    artifacts = Path(sys.argv[1]).resolve()
    head = sys.argv[2]
    if artifacts.parent != root / "artifacts/cycle4":
        raise ValueError("Cumulative evidence must belong to this invocation")
    commands = json.loads((artifacts / "current-commands.json").read_text())

    def run(name, argv):
        result = subprocess.run(argv, cwd=root, text=True, capture_output=True, check=True)
        path = artifacts / (name + ".log")
        path.write_text(result.stdout + result.stderr)
        commands.append({"id": name, "argv": argv, "exit_status": result.returncode,
                         "log": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
        return result.stdout

    collect_evidence(root, artifacts, head, commands, run)
    print("Cumulative runtime receipts recorded; external final review PENDING, acceptance_passed=false")


if __name__ == "__main__":
    main()
