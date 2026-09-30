from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install", "csa_portal")
class TestCsaPortalScaffold(TransactionCase):
    def test_scaffold_installation_and_optional_boundary(self):
        module = self.env["ir.module.module"].search([("name", "=", "csa_portal")])
        self.assertEqual(module.state, "installed")
        self.assertEqual(set(module.dependencies_id.mapped("name")), {"csa_distribution", "portal"})
        originals = self.env["ir.module.module"].search([
            ("name", "in", ["csa_core", "csa_distribution", "csa_sale", "csa_allocation", "csa_stock"]),
        ])
        self.assertNotIn("csa_portal", originals.dependencies_id.mapped("name"))
        portal_user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Synthetic Scaffold Member", "login": "csa-scaffold-member",
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        self.assertFalse(portal_user.has_group("csa_core.group_csa_user"))
        self.assertFalse(portal_user.has_group("csa_core.group_csa_manager"))
        for model in ("csa.membership", "csa.entitlement", "csa.entitlement.operator.event"):
            with self.assertRaises(AccessError):
                self.env[model].with_user(portal_user).search([])
