import copy
from datetime import date
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_modules import ORIGINAL_DEPENDENCIES, PORTAL_DEPENDENCIES, approved_modules, check_manifest
from verification import (DATABASE_IMAGE, DATABASE_SHM_BYTES, DATABASE_SHM_FREE_BYTES, ODOO_SHM_BYTES,
                          Verifier, assert_mounts, database_identifier, database_shared_memory,
                          require_new_database, test_results)
from upgrade_fixture import snapshot
from cumulative_evidence import (ASSESSMENT_COMMIT, ASSESSMENT_SHA256, CUMULATIVE_IDS,
                                 EXTERNAL_OWNERS, LIMITATIONS, RECEIPT_NAMES, collect_evidence,
                                 pending_external, validate_contract, validate_evidence, validate_receipts)


class TestVerifierGuards(unittest.TestCase):
    """Offline synthetic parser/guard fixtures, NOT Odoo product test results."""
    def setUp(self):
        scratch = Path(__file__).resolve().parents[2] / "artifacts"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "addons").mkdir()
        for name in ORIGINAL_DEPENDENCIES:
            (self.root / "addons" / name).mkdir()
        self.test_id = "odoo.addons.csa_core.tests.test_core.TestCore.test_example"
        self.discovery = {"imported": [self.test_id], "selected": {"at_install": [self.test_id], "post_install": []}}
        self.log = "odoo.addons.csa_core.tests.test_core: Starting TestCore.test_example ...\n0 failed, 0 error(s) of 1 tests\n"

    def test_original_five_remain_valid_without_portal(self):
        self.assertEqual(approved_modules(self.root), ORIGINAL_DEPENDENCIES)

    def test_optional_six_has_exact_dependencies(self):
        (self.root / "addons/csa_portal").mkdir()
        self.assertEqual(approved_modules(self.root)["csa_portal"], PORTAL_DEPENDENCIES)

    def test_seventh_module_and_missing_original_rejected(self):
        (self.root / "addons/csa_extra").mkdir()
        with self.assertRaises(ValueError):
            approved_modules(self.root)
        (self.root / "addons/csa_extra").rmdir()
        (self.root / "addons/csa_core").rmdir()
        with self.assertRaises(ValueError):
            approved_modules(self.root)

    def test_dependency_drift_rejected(self):
        module = self.root / "addons/csa_core"
        for name in ("__init__.py", "__manifest__.py", "models/__init__.py", "security/ir.model.access.csv", "views/.gitkeep"):
            target = module / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("")
        (module / "__manifest__.py").write_text(repr({
            "author": "CSA Operations", "installable": True, "version": "19.0.1.0.0",
            "license": "LGPL-3", "depends": ["base", "portal"],
        }))
        with self.assertRaises(ValueError):
            check_manifest(module, ["base"])

    def test_database_reuse_and_invalid_identifiers_rejected(self):
        with self.assertRaises(ValueError):
            require_new_database("retained", ["retained"])
        for value in ("Upper", "bad-name", "x' OR TRUE", "x" * 64, ""):
            with self.assertRaises(ValueError):
                database_identifier(value)
        require_new_database("fresh_123", ["retained"])

    def test_actual_named_log_and_discovery_agree(self):
        self.assertEqual(test_results(self.log, self.discovery)["passed"], [self.test_id])

    def test_snapshot_matches_its_json_roundtrip_without_dropping_values(self):
        env = MagicMock()
        env.registry = []
        env.__getitem__.return_value._fields = {
            key: MagicMock(type=kind) for key, kind in (("id", "integer"), ("partner_id", "many2one"), ("date", "date"))
        }
        records = env.__getitem__.return_value.with_context.return_value.search.return_value
        records.read.return_value = [{"id": 7, "partner_id": (3, "Fixture"), "date": date(2026, 9, 30)}]
        result = snapshot(env, {"fixture": ["id", "partner_id", "date"]})
        self.assertEqual(result, json.loads(json.dumps(result)))
        self.assertEqual(result["data"]["fixture"][0]["partner_id"], [3, "Fixture"])
        records.read.return_value[0]["id"] = 8
        self.assertNotEqual(snapshot(env, result["fields"])["sha256"], result["sha256"])

    def test_snapshot_relation_order_is_not_identity_but_membership_is(self):
        env = MagicMock()
        env.registry = []
        env.__getitem__.return_value._fields = {
            key: MagicMock(type=kind) for key, kind in (("id", "integer"), ("picking_ids", "one2many"), ("tag_ids", "many2many"))
        }
        records = env.__getitem__.return_value.with_context.return_value.search.return_value
        records.read.return_value = [{"id": 7, "picking_ids": [12, 11], "tag_ids": [5, 3]}]
        fields = {"fixture": ["id", "picking_ids", "tag_ids"]}
        baseline = snapshot(env, fields)
        records.read.return_value = [{"id": 7, "picking_ids": [11, 12], "tag_ids": [3, 5]}]
        self.assertEqual(snapshot(env, fields), baseline)
        for changed in ([11], [11, 13], [11, 12, 13]):
            records.read.return_value = [{"id": 7, "picking_ids": changed, "tag_ids": [3, 5]}]
            self.assertNotEqual(snapshot(env, fields)["sha256"], baseline["sha256"])

    def test_snapshot_does_not_reorder_scalar_arrays_or_many2one_pairs(self):
        env = MagicMock()
        env.registry = []
        env.__getitem__.return_value._fields = {
            key: MagicMock(type=kind) for key, kind in (("partner_id", "many2one"), ("payload", "json"))
        }
        records = env.__getitem__.return_value.with_context.return_value.search.return_value
        records.read.return_value = [{"partner_id": (3, "Fixture"), "payload": [12, 11]}]
        fields = {"fixture": ["partner_id", "payload"]}
        baseline = snapshot(env, fields)
        self.assertEqual(baseline["data"]["fixture"][0], {"partner_id": [3, "Fixture"], "payload": [12, 11]})
        records.read.return_value[0]["payload"] = [11, 12]
        self.assertNotEqual(snapshot(env, fields)["sha256"], baseline["sha256"])

    def test_zero_and_missing_results_rejected(self):
        for log in ("", "0 failed, 0 error(s) of 0 tests", self.log.splitlines()[0]):
            with self.assertRaises(ValueError):
                test_results(log, self.discovery)

    def test_required_skip_failure_error_and_retry_rejected(self):
        for log in (self.log + "skipped TestCore.test_example", self.log + "Retrying a failed test",
                    self.log.replace("0 failed", "1 failed"), self.log.replace("0 error", "1 error")):
            with self.assertRaises(ValueError):
                test_results(log, self.discovery)

    def test_missing_selected_identity_rejected(self):
        discovery = copy.deepcopy(self.discovery)
        discovery["selected"]["post_install"] = ["odoo.addons.csa_portal.tests.test_scaffold.Missing.test_missing"]
        with self.assertRaises(ValueError):
            test_results(self.log, discovery)

    def test_missing_mapping_evidence_rejected(self):
        verifier = Verifier.__new__(Verifier)
        verifier.artifacts = self.root
        verifier.checks = {"probe": {"passed": True, "evidence_output": "probe.log"}}
        check = {"id": "probe", "kind": "command", "evidence_output": "probe.log"}
        with self.assertRaises(ValueError):
            verifier.validate_check(check)
        (self.root / "probe.log").write_text("synthetic guard fixture")
        verifier.validate_check(check)
        verifier.checks["probe"]["passed"] = False
        with self.assertRaises(ValueError):
            verifier.validate_check(check)

    def test_missing_parent_writer_concurrency_proof_rejected(self):
        verifier = Verifier.__new__(Verifier)
        verifier.artifacts = self.root
        verifier.checks = {}
        original = [
            'request_first_duplicate_busy_replay_lock_snapshot', 'request_first_parallel_member_lock_busy_then_snapshot',
            'conflicting_parallel_dispositions', 'parallel_different_date_membership_quota', 'lock_first_stale_RR',
            'membership_cancel_first', 'distribution_cancel_first', 'ownership_change_first', 'policy_edit_first',
            'native_fulfillment_first', 'generation_stale_eligible_count', 'cutoff_crosses_retry',
            'independent_transaction_fault_rollback', 'native_whole_request_retry_exhaustion_no_success',
        ]
        parents = ['site_company_' + order + '_' + action for order in ('writer_first', 'request_first')
                   for action in ('skip', 'donation_intent')]
        result = dict(passed=True, independent_cursors=True, native_locks_not_mocked=True, framework_retrying=True)
        verifier.shell = MagicMock()
        for missing in parents:
            result['cases'] = [{'case': name, 'passed': True} for name in original + parents if name != missing]
            verifier.shell.return_value = 'CSA_CONCURRENCY_JSON=' + json.dumps(result)
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                verifier.member_concurrency('synthetic_db')
        self.assertNotIn('member-concurrency', verifier.checks)
        result['cases'] = [{'case': name, 'passed': True} for name in original + parents]
        verifier.shell.return_value = 'CSA_CONCURRENCY_JSON=' + json.dumps(result)
        verifier.member_concurrency('synthetic_db')
        self.assertTrue(verifier.checks['member-concurrency']['passed'])

    def test_unmapped_stage_requirement_rejected(self):
        verifier = Verifier.__new__(Verifier)
        verifier.root = self.root
        verifier.five = False
        (self.root / "scripts").mkdir()
        from verification import BASELINE
        (self.root / "scripts/cycle4_verification_contract.json").write_text(json.dumps({
            "schema_version": 1, "stage": "preparation", "baseline": BASELINE, "requirements": [],
        }))
        (self.root / "scripts/cycle4_acceptance_contract.json").write_text(json.dumps({
            "requirements": [{"id": "PREP-01", "first_stage": "preparation"}],
        }))
        with self.assertRaises(ValueError):
            verifier.validate_mapping()

    def cumulative_fixture(self):
        from verification import BASELINE
        scripts = Path(__file__).resolve().parents[1]
        mapping = json.loads((scripts / "cycle4_verification_contract.json").read_text())
        requirements = json.loads((scripts / "cycle4_acceptance_contract.json").read_text())["requirements"]
        return mapping, requirements, BASELINE

    def test_committed_cumulative_contract_accounts_for_all_49_requirements(self):
        mapping, requirements, baseline = self.cumulative_fixture()
        validate_contract(mapping, requirements, baseline)
        self.assertEqual(len(mapping["requirements"]), 49)
        self.assertTrue(CUMULATIVE_IDS.issubset({item["requirement_id"] for item in mapping["requirements"]}))

    def test_earlier_stage_cannot_mask_cumulative_requirements(self):
        mapping, requirements, baseline = self.cumulative_fixture()
        for stage in ("preparation", "readonly", "actions"):
            masked = copy.deepcopy(mapping)
            masked["stage"] = stage
            masked["requirements"] = [item for item in masked["requirements"] if item["requirement_id"] not in CUMULATIVE_IDS]
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                validate_contract(masked, requirements, baseline)

    def test_every_missing_duplicate_or_empty_cumulative_mapping_rejected(self):
        mapping, requirements, baseline = self.cumulative_fixture()
        for identity in sorted(CUMULATIVE_IDS):
            for mode in ("missing", "duplicate", "empty", "missing_command"):
                changed = copy.deepcopy(mapping)
                item = next(item for item in changed["requirements"] if item["requirement_id"] == identity)
                if mode == "missing":
                    changed["requirements"].remove(item)
                elif mode == "duplicate":
                    changed["requirements"].append(copy.deepcopy(item))
                elif mode == "empty":
                    item["checks"] = []
                else:
                    item["checks"] = [{"id": "install-six"}]
                with self.subTest(identity=identity, mode=mode), self.assertRaises(ValueError):
                    validate_contract(changed, requirements, baseline)

    def test_missing_external_gate_or_builder_approval_rejected(self):
        mapping, requirements, baseline = self.cumulative_fixture()
        for value in ({}, {**EXTERNAL_OWNERS, "CUM-04": "builder:approved"}):
            mapping["external_gates"] = value
            with self.assertRaises(ValueError):
                validate_contract(mapping, requirements, baseline)

    def test_missing_cumulative_artifact_cannot_be_green(self):
        verifier = Verifier.__new__(Verifier)
        verifier.artifacts = self.root
        verifier.checks = {"cumulative-evidence": {"passed": True, "evidence_output": "cumulative-evidence.json"}}
        with self.assertRaises(ValueError):
            verifier.validate_check({"id": "cumulative-evidence", "kind": "command", "evidence_output": "cumulative-evidence.json"})

    def test_pending_external_states_bind_exact_candidate_never_approve(self):
        head = "1" * 40
        gates = pending_external(head)
        self.assertEqual(set(gates), set(EXTERNAL_OWNERS))
        self.assertTrue(all(item["state"] == "pending_external" and item["candidate_commit"] == head for item in gates.values()))
        self.assertNotEqual(gates, pending_external("2" * 40))

    def cumulative_evidence_fixture(self):
        head = "1" * 40
        return {"candidate_commit": head, "external_gates": pending_external(head), "acceptance_passed": False,
                "source_manifest": {"synthetic": "parser-fixture"}, "artifact_receipts": {"synthetic": "parser-fixture"},
                "command_receipts": [{"synthetic": "parser-fixture"}], "limitations": dict(LIMITATIONS),
                "security_assessment": {"task_id": "t_039db1dc", "run_id": 103, "assessor": "c1ph3r",
                                        "reviewed_commit": ASSESSMENT_COMMIT, "packet_sha256": ASSESSMENT_SHA256,
                                        "blocking_findings": [], "candidate_addons_byte_identical": True,
                                        "approval_transfers": False}}

    def test_self_awarded_external_evidence_and_stale_candidate_rejected(self):
        head = "1" * 40
        validate_evidence(self.cumulative_evidence_fixture(), head)
        for value in (True, "approved", {"approved": True, "review_outcome": "approved", "reviewed_commit": head}):
            evidence = self.cumulative_evidence_fixture()
            evidence["external_gates"]["CUM-04"] = value
            with self.assertRaises(ValueError):
                validate_evidence(evidence, head)
        evidence = self.cumulative_evidence_fixture()
        evidence["acceptance_passed"] = True
        with self.assertRaises(ValueError):
            validate_evidence(evidence, head)
        with self.assertRaises(ValueError):
            validate_evidence(self.cumulative_evidence_fixture(), "2" * 40)

    def test_cumulative_assessment_mismatch_missing_receipts_and_scope_rejected(self):
        for key in ("source_manifest", "artifact_receipts", "command_receipts", "security_assessment", "limitations"):
            evidence = self.cumulative_evidence_fixture()
            evidence.pop(key)
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_evidence(evidence, "1" * 40)
        for key, value in (("reviewed_commit", "2" * 40), ("blocking_findings", ["unresolved"]),
                           ("approval_transfers", True), ("candidate_addons_byte_identical", False)):
            evidence = self.cumulative_evidence_fixture()
            evidence["security_assessment"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_evidence(evidence, "1" * 40)
        evidence = self.cumulative_evidence_fixture()
        evidence["limitations"]["farm_activation"] = True
        with self.assertRaises(ValueError):
            validate_evidence(evidence, "1" * 40)

    def test_missing_or_altered_assessment_packet_rejected(self):
        with self.assertRaises(FileNotFoundError):
            collect_evidence(self.root, self.root, "1" * 40, [], MagicMock())
        packet = self.root / "docs/security/cycle4-assessment-27a1ddc.txt"
        packet.parent.mkdir(parents=True)
        packet.write_text("synthetic NOT independent security approval")
        run = MagicMock()
        with self.assertRaises(ValueError):
            collect_evidence(self.root, self.root, "1" * 40, [], run)
        run.assert_not_called()

    def test_cumulative_receipt_hash_and_missing_runtime_receipt_rejected(self):
        import hashlib
        for name in RECEIPT_NAMES:
            (self.root / name).write_text("synthetic parser fixture")
        evidence = {"artifact_receipts": {name: hashlib.sha256((self.root / name).read_bytes()).hexdigest() for name in RECEIPT_NAMES},
                    "source_manifest": {"install-six.json": hashlib.sha256((self.root / "install-six.json").read_bytes()).hexdigest()},
                    "command_receipts": []}
        validate_receipts(evidence, self.root, self.root)
        missing = copy.deepcopy(evidence)
        missing["artifact_receipts"].pop("upgrade.json")
        with self.assertRaises(ValueError):
            validate_receipts(missing, self.root, self.root)
        (self.root / "upgrade.json").write_text("tampered receipt")
        with self.assertRaises(ValueError):
            validate_receipts(evidence, self.root, self.root)

    def test_wrong_database_scope_and_bounds_rejected(self):
        verifier = Verifier.__new__(Verifier)
        verifier.project = "isolated"
        info = {"Config": {"Image": DATABASE_IMAGE, "Labels": {"com.docker.compose.project": "isolated", "com.docker.compose.service": "db"}},
                "State": {"Health": {"Status": "healthy"}},
                "HostConfig": {"Memory": 768 * 1024 ** 2, "NanoCpus": 750000000, "PortBindings": {}, "ShmSize": DATABASE_SHM_BYTES},
                "Mounts": [{"Type": "volume", "Name": "isolated_postgres-data"}]}
        verifier.validate_database_container(info)
        for key, value in (("PortBindings", {"5432/tcp": [{}]}), ("Memory", 0), ("NanoCpus", 0),
                           ("ShmSize", 64 * 1024 ** 2), ("ShmSize", 256 * 1024 ** 2),
                           ("ShmSize", 0), ("ShmSize", 1024 ** 3)):
            bad = copy.deepcopy(info)
            bad["HostConfig"][key] = value
            with self.assertRaises(ValueError):
                verifier.validate_database_container(bad)
        bad = copy.deepcopy(info)
        bad["HostConfig"].pop("ShmSize")
        with self.assertRaises(ValueError):
            verifier.validate_database_container(bad)
        bad = copy.deepcopy(info)
        bad["Config"]["Image"] = "postgres:latest"
        with self.assertRaises(ValueError):
            verifier.validate_database_container(bad)
        info["Mounts"][0]["Name"] = "odoo-csa-cycle1_postgres-data"
        with self.assertRaises(ValueError):
            verifier.validate_database_container(info)

    def test_mount_project_and_readonly_guards(self):
        info = {"Config": {"Labels": {"com.docker.compose.project": "isolated", "com.docker.compose.service": "odoo"}},
                "HostConfig": {"Memory": 2 * 1024 ** 3, "NanoCpus": 1500000000, "ShmSize": ODOO_SHM_BYTES},
                "Mounts": [{"Type": "bind", "Source": "/source", "Destination": "/mnt/extra-addons", "RW": False},
                           {"Type": "bind", "Source": "/scripts", "Destination": "/mnt/verify", "RW": False},
                           {"Type": "volume", "Name": "isolated_odoo-data", "Destination": "/var/lib/odoo"}]}
        assert_mounts(info, Path("/source"), Path("/scripts"), "isolated")
        for field, value in (("Source", "/retired"), ("RW", True)):
            bad = copy.deepcopy(info)
            bad["Mounts"][0][field] = value
            with self.assertRaises(ValueError):
                assert_mounts(bad, Path("/source"), Path("/scripts"), "isolated")
        for value in (0, 64 * 1024 ** 2, DATABASE_SHM_BYTES):
            bad = copy.deepcopy(info)
            bad["HostConfig"]["ShmSize"] = value
            with self.subTest(shm=value), self.assertRaises(ValueError):
                assert_mounts(bad, Path("/source"), Path("/scripts"), "isolated")
        with self.assertRaises(ValueError):
            assert_mounts(info, Path("/source"), Path("/scripts"), "legacy")
        info["Mounts"][2]["Name"] = "odoo-csa-cycle1_odoo-data"
        with self.assertRaises(ValueError):
            assert_mounts(info, Path("/source"), Path("/scripts"), "isolated")

    def test_database_tmpfs_capacity_bounds_and_malformed_evidence(self):
        header = "1B-blocks Avail\n"
        for available in (DATABASE_SHM_FREE_BYTES, DATABASE_SHM_BYTES):
            result = database_shared_memory(header + f"{DATABASE_SHM_BYTES} {available}\n")
            self.assertEqual(result["available_bytes"], available)
        for output in ("", header, header + "invalid 123", header + "123",
                       header + f"{64 * 1024 ** 2} {64 * 1024 ** 2}",
                       header + f"{256 * 1024 ** 2} {DATABASE_SHM_FREE_BYTES}",
                       header + f"{DATABASE_SHM_BYTES} {DATABASE_SHM_FREE_BYTES - 1}",
                       header + f"{DATABASE_SHM_BYTES} {DATABASE_SHM_BYTES + 1}"):
            with self.subTest(output=output), self.assertRaises(ValueError):
                database_shared_memory(output)

    def test_database_capacity_probe_records_actual_identity_and_fails_closed(self):
        verifier = Verifier.__new__(Verifier)
        verifier.checks = {}
        verifier.compose_run = MagicMock(return_value=f"1B-blocks Avail\n{DATABASE_SHM_BYTES} {DATABASE_SHM_BYTES}\n")
        info = {"Id": "synthetic-db", "Image": "sha256:synthetic", "HostConfig": {"Memory": 768 * 1024 ** 2}}
        verifier.database_capacity_probe(info)
        result = verifier.checks["database-runtime"]
        self.assertTrue(result["passed"])
        self.assertEqual(result["container"], info["Id"])
        self.assertEqual(result["image"], info["Image"])
        self.assertEqual(result["shared_memory"]["size_bytes"], DATABASE_SHM_BYTES)
        verifier.checks = {}
        verifier.compose_run.return_value = "1B-blocks Avail\n67108864 67108864\n"
        with self.assertRaises(ValueError):
            verifier.database_capacity_probe(info)
        self.assertNotIn("database-runtime", verifier.checks)

    def test_approved_recovery_preserves_distinct_compose_limits(self):
        text = (Path(__file__).resolve().parents[1] / "compose.verify.yml").read_text()
        database, application = text.split("  odoo:\n", 1)
        self.assertEqual(DATABASE_SHM_BYTES, 536870912)
        self.assertEqual(DATABASE_SHM_FREE_BYTES, 134217728)
        self.assertEqual(ODOO_SHM_BYTES, 268435456)
        for section, expected in ((database, ("shm_size: 512m", "mem_limit: 768m", "cpus: 0.75")),
                                  (application, ("shm_size: 256m", "mem_limit: 2g", "cpus: 1.5"))):
            for setting in expected:
                self.assertEqual(section.count(setting), 1)

    def test_host_capacity_evidence_and_insufficient_resources(self):
        verifier = Verifier.__new__(Verifier)
        verifier.root = self.root
        verifier.checks = {}
        with patch("verification.Path.read_text", return_value="MemAvailable: 4194304 kB\n"), \
                patch("verification.shutil.disk_usage") as usage:
            usage.return_value.free = 10 * 1024 ** 3
            verifier.capacity_preflight()
            self.assertTrue(verifier.checks["capacity"]["passed"])
            self.assertEqual(verifier.checks["capacity"]["available_memory_bytes"], 4 * 1024 ** 3)
            usage.return_value.free -= 1
            with self.assertRaises(ValueError):
                verifier.capacity_preflight()
        with patch("verification.Path.read_text", return_value="MemAvailable: 4194303 kB\n"), \
                patch("verification.shutil.disk_usage") as usage:
            usage.return_value.free = 10 * 1024 ** 3
            with self.assertRaises(ValueError):
                verifier.capacity_preflight()
