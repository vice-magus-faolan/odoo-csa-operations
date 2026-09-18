from datetime import date, timedelta

from odoo.tests.common import TransactionCase
from psycopg2 import IntegrityError


class TestCsaDistribution(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.partner = self.env["res.partner"].create({"name": "Member"})
        self.season = self.env["csa.season"].create({
            "name": "Autumn", "company_id": self.company.id,
            "date_start": date.today(), "date_end": date.today() + timedelta(days=14),
        })
        self.default_site = self.env["csa.drop.site"].create({
            "name": "Default Site", "company_id": self.company.id,
        })
        self.alternate_site = self.env["csa.drop.site"].create({
            "name": "Alternate Site", "company_id": self.company.id,
        })
        self.plan = self.env["csa.share.plan"].create({
            "name": "Full Share", "season_id": self.season.id,
            "default_drop_site_id": self.default_site.id,
        })
        self.first_distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id, "distribution_date": date.today(),
            "state": "open",
        })
        self.second_distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id,
            "distribution_date": date.today() + timedelta(days=7), "state": "open",
        })
        self.membership = self.env["csa.membership"].create({
            "partner_id": self.partner.id, "share_plan_id": self.plan.id,
        })

    def test_generation_is_idempotent_and_primary_identity_is_unique(self):
        self.membership._generate_entitlements()
        self.membership._generate_entitlements()
        entitlements = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
        ])
        self.assertEqual(len(entitlements), 2)
        with self.cr.savepoint(), self.assertRaises(IntegrityError):
            self.env["csa.entitlement"].create({
                "membership_id": self.membership.id,
                "distribution_id": self.first_distribution.id,
                "drop_site_id": self.default_site.id,
            })

    def test_one_week_site_override_preserves_membership_default(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        entitlement.action_set_drop_site_override(
            self.alternate_site, "Member travel exception"
        )
        self.assertEqual(entitlement.effective_drop_site_id, self.alternate_site)
        self.assertEqual(self.membership.drop_site_id, self.default_site)
        self.assertEqual(entitlement.drop_site_override_reason, "Member travel exception")

    def test_membership_cancellation_preserves_delivered_history(self):
        self.membership._generate_entitlements()
        delivered = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        pending = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.second_distribution.id),
        ])
        delivered.action_mark_ready()
        delivered.action_mark_delivered()
        self.membership.action_cancel()
        self.assertEqual(delivered.state, "delivered")
        self.assertEqual(pending.state, "cancelled")
