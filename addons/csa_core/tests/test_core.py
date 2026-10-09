from datetime import date

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestCsaCore(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.partner = self.env["res.partner"].create({"name": "Member One"})
        self.season = self.env["csa.season"].create({
            "name": "Summer", "company_id": self.company.id,
            "date_start": date.today(), "date_end": date.today(),
        })
        self.site = self.env["csa.drop.site"].create({
            "name": "North Site", "company_id": self.company.id,
        })
        self.plan = self.env["csa.share.plan"].create({
            "name": "Vegetable", "season_id": self.season.id,
            "default_drop_site_id": self.site.id, "capacity": 1,
        })
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "CSA Manager", "login": "csa-manager",
            "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, manager_group.id])],
        })

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def test_membership_capacity_requires_a_reasoned_override(self):
        membership_model = self.env["csa.membership"]
        membership_model.create({
            "partner_id": self.partner.id, "share_plan_id": self.plan.id,
        })
        with self.assertRaises(ValidationError):
            membership_model.create({
                "partner_id": self.env["res.partner"].create({"name": "Member Two"}).id,
                "share_plan_id": self.plan.id,
            })
        override = self._as_manager(membership_model).action_create_capacity_override({
            "partner_id": self.env["res.partner"].create({"name": "Member Three"}).id,
            "share_plan_id": self.plan.id,
        }, "Board-approved additional share")
        self.assertTrue(override.capacity_override)

    def test_manager_cannot_bypass_membership_state_or_capacity_override_audit(self):
        membership_model = self.env["csa.membership"]
        membership = membership_model.create({
            "partner_id": self.partner.id, "share_plan_id": self.plan.id,
        })
        manager_membership = self._as_manager(membership)
        with self.assertRaises(AccessError):
            manager_membership.write({"state": "cancelled"})
        with self.assertRaises(AccessError):
            self._as_manager(membership_model).create({
                "partner_id": self.env["res.partner"].create({"name": "Bypass Attempt"}).id,
                "share_plan_id": self.plan.id,
                "capacity_override": True,
                "capacity_override_reason": "Forged generic write",
            })

        override = self._as_manager(membership_model).action_create_capacity_override({
            "partner_id": self.env["res.partner"].create({"name": "Authorized Override"}).id,
            "share_plan_id": self.plan.id,
        }, "Board-approved additional share")
        self.assertTrue(override.capacity_override)
        self.assertEqual(override.capacity_override_reason, "Board-approved additional share")
        self.assertEqual(override.capacity_override_by_id, self.manager)
        self.assertTrue(override.capacity_override_at)
        with self.assertRaises(AccessError):
            self._as_manager(override).write({"capacity_override_reason": "Tampered"})
        with self.assertRaises(AccessError):
            self._as_manager(override).write({"capacity_override": False})

    def test_context_defaults_cannot_forge_membership_lifecycle_or_exception_audit(self):
        membership_model = self.env["csa.membership"]
        forged_model = membership_model.with_context(
            default_state="cancelled",
            default_capacity_override=True,
            default_capacity_override_reason="Forged context default",
        )
        with self.assertRaises(AccessError):
            forged_model.default_get(["state", "capacity_override"])
        with self.assertRaises(AccessError):
            forged_model.create({
                "partner_id": self.partner.id,
                "share_plan_id": self.plan.id,
            })

        override = self._as_manager(membership_model).with_context(
            default_state="cancelled",
            default_capacity_override=False,
        ).action_create_capacity_override({
            "partner_id": self.env["res.partner"].create({"name": "Context-safe Override"}).id,
            "share_plan_id": self.plan.id,
        }, "Board-approved additional share")
        self.assertEqual(override.state, "active")
        self.assertTrue(override.capacity_override)
        self.assertEqual(override.capacity_override_by_id, self.manager)
        self.assertTrue(override.capacity_override_at)

    def test_company_record_rule_hides_other_company_memberships(self):
        other_company = self.env["res.company"].create({"name": "Other Farm"})
        other_partner = self.env["res.partner"].create({"name": "Other Member"})
        other_season = self.env["csa.season"].create({
            "name": "Other Season", "company_id": other_company.id,
            "date_start": date.today(), "date_end": date.today(),
        })
        other_site = self.env["csa.drop.site"].create({
            "name": "Other Site", "company_id": other_company.id,
        })
        other_plan = self.env["csa.share.plan"].create({
            "name": "Other Plan", "season_id": other_season.id,
            "default_drop_site_id": other_site.id,
        })
        other_membership = self.env["csa.membership"].create({
            "partner_id": other_partner.id, "share_plan_id": other_plan.id,
        })
        csa_user_group = self.env.ref("csa_core.group_csa_user")
        internal_group = self.env.ref("base.group_user")
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Other Company CSA User", "login": "other-csa-user",
            "company_id": other_company.id,
            "company_ids": [(6, 0, [other_company.id])],
            "group_ids": [(6, 0, [internal_group.id, csa_user_group.id])],
        })
        visible = self.env["csa.membership"].with_user(user).with_context(
            allowed_company_ids=[other_company.id]
        ).search([])
        self.assertEqual(visible, other_membership)

    def test_drop_site_company_is_creation_identity_without_optional_modules(self):
        other = self.env["res.company"].create({"name": "SYNTHETIC site identity farm"})
        self.manager.write({"company_ids": [(4, other.id)]})
        sites = self.env["csa.drop.site"].create([
            {"name": "SYNTHETIC unused site", "company_id": self.company.id},
            {"name": "SYNTHETIC other farm site", "company_id": other.id},
        ])
        manager_sites = (self.site | sites).with_user(self.manager).with_context(
            allowed_company_ids=[self.company.id, other.id]
        )
        before = manager_sites.read()
        # Includes a referenced and an unreferenced site, and a mixed batch
        # whose first row would otherwise be a same-company metadata write.
        for records, company in ((self.site, other), (sites[:1], other), (sites, self.company)):
            with self.assertRaises(ValidationError), self.env.cr.savepoint():
                records.with_env(manager_sites.env).write({"company_id": company.id, "name": "SYNTHETIC forbidden retarget"})
        self.assertEqual(manager_sites.read(), before)
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.site.sudo().with_context(csa_identity_override=True).write({"company_id": other.id})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.site.with_user(self.env.ref("base.public_user")).write({"company_id": self.company.id})
        self._as_manager(self.site).write({"company_id": self.company.id, "capacity": 3})
        self.assertEqual(self.site.company_id, self.company)
        self.assertEqual(self.site.capacity, 3)
        self.assertEqual(sites[1].company_id, other)
