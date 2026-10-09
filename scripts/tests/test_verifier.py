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
from verification import (DATABASE_IMAGE, DATABASE_SHM_BYTES, DATABASE_SHM_FREE_BYTES,
                          Verifier, assert_mounts, database_identifier, database_shared_memory,
                          require_new_database, test_results)
from upgrade_fixture import snapshot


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

    def test_wrong_database_scope_and_bounds_rejected(self):
        verifier = Verifier.__new__(Verifier)
        verifier.project = "isolated"
        info = {"Config": {"Image": DATABASE_IMAGE, "Labels": {"com.docker.compose.project": "isolated", "com.docker.compose.service": "db"}},
                "State": {"Health": {"Status": "healthy"}},
                "HostConfig": {"Memory": 768 * 1024 ** 2, "NanoCpus": 750000000, "PortBindings": {}, "ShmSize": DATABASE_SHM_BYTES},
                "Mounts": [{"Type": "volume", "Name": "isolated_postgres-data"}]}
        verifier.validate_database_container(info)
        for key, value in (("PortBindings", {"5432/tcp": [{}]}), ("Memory", 0), ("NanoCpus", 0),
                           ("ShmSize", 64 * 1024 ** 2), ("ShmSize", 0), ("ShmSize", 1024 ** 3)):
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
                "HostConfig": {"Memory": 2 * 1024 ** 3, "NanoCpus": 1500000000},
                "Mounts": [{"Type": "bind", "Source": "/source", "Destination": "/mnt/extra-addons", "RW": False},
                           {"Type": "bind", "Source": "/scripts", "Destination": "/mnt/verify", "RW": False},
                           {"Type": "volume", "Name": "isolated_odoo-data", "Destination": "/var/lib/odoo"}]}
        assert_mounts(info, Path("/source"), Path("/scripts"), "isolated")
        for field, value in (("Source", "/retired"), ("RW", True)):
            bad = copy.deepcopy(info)
            bad["Mounts"][0][field] = value
            with self.assertRaises(ValueError):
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
