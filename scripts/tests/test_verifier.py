import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_modules import ORIGINAL_DEPENDENCIES, PORTAL_DEPENDENCIES, approved_modules, check_manifest
from verification import Verifier, assert_mounts, database_identifier, require_new_database, test_results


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
        info = {"Config": {"Labels": {"com.docker.compose.project": "isolated", "com.docker.compose.service": "db"}},
                "State": {"Health": {"Status": "healthy"}},
                "HostConfig": {"Memory": 768 * 1024 ** 2, "NanoCpus": 750000000, "PortBindings": {}},
                "Mounts": [{"Type": "volume", "Name": "isolated_postgres-data"}]}
        verifier.validate_database_container(info)
        for key, value in (("PortBindings", {"5432/tcp": [{}]}), ("Memory", 0), ("NanoCpus", 0)):
            bad = copy.deepcopy(info)
            bad["HostConfig"][key] = value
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
