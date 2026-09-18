from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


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
        override = membership_model.create({
            "partner_id": self.env["res.partner"].create({"name": "Member Three"}).id,
            "share_plan_id": self.plan.id,
            "capacity_override": True,
            "capacity_override_reason": "Board-approved additional share",
        })
        self.assertTrue(override.capacity_override)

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
