"""Check populated-upgrade snapshot identity independently of Odoo."""

from datetime import date
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from upgrade_fixture import snapshot


class UpgradeSnapshotTests(unittest.TestCase):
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
