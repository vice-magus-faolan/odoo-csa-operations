from datetime import date, timedelta

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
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
        self.second_alternate_site = self.env["csa.drop.site"].create({
            "name": "Second Alternate Site", "company_id": self.company.id,
        })
        self.plan = self.env["csa.share.plan"].create({
            "name": "Full Share", "season_id": self.season.id,
            "default_drop_site_id": self.default_site.id,
        })
        self.first_distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id, "distribution_date": date.today(),
        })
        self.second_distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id,
            "distribution_date": date.today() + timedelta(days=7),
        })
        self.first_distribution.action_open()
        self.second_distribution.action_open()
        self.membership = self.env["csa.membership"].create({
            "partner_id": self.partner.id, "share_plan_id": self.plan.id,
        })
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "CSA Manager", "login": "distribution-manager",
            "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, manager_group.id])],
        })
        user_group = self.env.ref("csa_core.group_csa_user")
        self.csa_user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "CSA User", "login": "distribution-user",
            "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, user_group.id])],
        })

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def _as_csa_user(self, recordset):
        return recordset.with_user(self.csa_user).with_context(allowed_company_ids=[self.company.id])

    def test_generation_is_idempotent_and_generic_primary_creation_is_denied(self):
        self.membership._generate_entitlements()
        self.membership._generate_entitlements()
        entitlements = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
        ])
        self.assertEqual(len(entitlements), 2)
        with self.assertRaises(AccessError):
            self._as_manager(self.env["csa.entitlement"]).create({
                "membership_id": self.membership.id,
                "distribution_id": self.first_distribution.id,
                "drop_site_id": self.default_site.id,
            })

    def test_manager_cannot_create_primary_entitlement_after_member_lock(self):
        future_membership = self.env["csa.membership"].create({
            "partner_id": self.partner.id,
            "share_plan_id": self.plan.id,
            "start_date": date.today() + timedelta(days=7),
        })
        self._as_manager(self.first_distribution).action_lock_members()
        manager_entitlements = self._as_manager(self.env["csa.entitlement"])
        identity_values = {
            "membership_id": future_membership.id,
            "distribution_id": self.first_distribution.id,
            "drop_site_id": self.default_site.id,
        }

        with self.assertRaises(AccessError):
            manager_entitlements.with_context(
                default_membership_id=future_membership.id,
                default_distribution_id=self.first_distribution.id,
                default_drop_site_id=self.default_site.id,
            ).default_get(["membership_id", "distribution_id", "drop_site_id"])

        with self.assertRaises(AccessError):
            manager_entitlements.create(identity_values)

        with self.assertRaises(AccessError):
            manager_entitlements.with_context(
                default_membership_id=future_membership.id,
                default_distribution_id=self.first_distribution.id,
                default_drop_site_id=self.default_site.id,
            ).create({})

    def test_generation_only_creates_active_eligible_entitlements(self):
        future_membership = self.env["csa.membership"].create({
            "partner_id": self.partner.id,
            "share_plan_id": self.plan.id,
            "start_date": date.today() + timedelta(days=7),
        })
        self._as_manager(self.first_distribution).action_lock_members()

        future_membership._generate_entitlements()

        generated = self.env["csa.entitlement"].search([
            ("membership_id", "=", future_membership.id),
        ])
        self.assertEqual(generated.distribution_id, self.second_distribution)

    def test_generation_boundary_rejects_ineligible_identity(self):
        identity_values = {
            "membership_id": self.membership.id,
            "distribution_id": self.first_distribution.id,
            "drop_site_id": self.default_site.id,
        }
        self._as_manager(self.first_distribution).action_lock_members()
        with self.assertRaises(ValidationError):
            self.env["csa.entitlement"]._create_from_membership_generation([identity_values])

        future_membership = self.env["csa.membership"].create({
            "partner_id": self.partner.id,
            "share_plan_id": self.plan.id,
            "start_date": date.today() + timedelta(days=8),
        })
        with self.assertRaises(ValidationError):
            self.env["csa.entitlement"]._create_from_membership_generation([{
                "membership_id": future_membership.id,
                "distribution_id": self.second_distribution.id,
                "drop_site_id": self.default_site.id,
            }])

        other_company = self.env["res.company"].create({"name": "Other CSA"})
        other_site = self.env["csa.drop.site"].create({
            "name": "Other Site", "company_id": other_company.id,
        })
        other_season = self.env["csa.season"].create({
            "name": "Other Autumn", "company_id": other_company.id,
            "date_start": date.today(), "date_end": date.today() + timedelta(days=14),
        })
        other_distribution = self.env["csa.distribution"].create({
            "season_id": other_season.id, "distribution_date": date.today(),
        })
        with self.assertRaises(ValidationError):
            self.env["csa.entitlement"]._create_from_membership_generation([{
                "membership_id": self.membership.id,
                "distribution_id": other_distribution.id,
                "drop_site_id": other_site.id,
            }])

        self._as_manager(self.membership).action_cancel()
        with self.assertRaises(ValidationError):
            self.env["csa.entitlement"]._create_from_membership_generation([{
                "membership_id": self.membership.id,
                "distribution_id": self.second_distribution.id,
                "drop_site_id": self.default_site.id,
            }])

    def test_one_week_site_override_preserves_membership_default(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        self._as_manager(entitlement).action_set_drop_site_override(
            self.alternate_site, "Member travel exception"
        )
        self.assertEqual(entitlement.effective_drop_site_id, self.alternate_site)
        self.assertEqual(self.membership.drop_site_id, self.default_site)
        self.assertEqual(entitlement.drop_site_override_reason, "Member travel exception")

    def test_context_defaults_cannot_forge_distribution_or_entitlement_state(self):
        with self.assertRaises(AccessError):
            self.env["csa.distribution"].with_context(
                default_state="completed"
            ).default_get(["state"])
        with self.assertRaises(AccessError):
            self.env["csa.distribution"].with_context(
                default_state="completed"
            ).create({
                "season_id": self.season.id,
                "distribution_date": date.today() + timedelta(days=14),
            })

        self.membership._generate_entitlements()
        with self.assertRaises(AccessError):
            self.env["csa.entitlement"].with_context(
                default_state="delivered",
                default_drop_site_override_id=self.alternate_site.id,
            ).default_get(["state", "drop_site_override_id"])
        with self.assertRaises(AccessError):
            self.env["csa.entitlement"].with_context(
                default_state="delivered",
                default_drop_site_override_id=self.alternate_site.id,
            ).create({
                "membership_id": self.membership.id,
                "distribution_id": self.first_distribution.id,
                "drop_site_id": self.default_site.id,
            })

    def test_member_lock_evidence_requires_the_authorized_lock_action(self):
        distribution_model = self._as_manager(self.env["csa.distribution"])
        values = {
            "season_id": self.season.id,
            "distribution_date": date.today() + timedelta(days=14),
            "member_locked_by_id": self.manager.id,
            "member_locked_at": "2026-09-29 12:00:00",
        }

        with self.assertRaises(AccessError):
            distribution_model.create(values)
        with self.assertRaises(AccessError):
            distribution_model.with_context(
                default_member_locked_by_id=self.manager.id,
                default_member_locked_at="2026-09-29 12:00:00",
            ).default_get(["member_locked_by_id", "member_locked_at"])
        with self.assertRaises(AccessError):
            distribution_model.with_context(
                default_member_locked_by_id=self.manager.id,
                default_member_locked_at="2026-09-29 12:00:00",
            ).create({
                "season_id": self.season.id,
                "distribution_date": date.today() + timedelta(days=14),
            })

        self._as_manager(self.first_distribution).action_lock_members()
        copied_values = self.first_distribution.copy_data({
            "distribution_date": date.today() + timedelta(days=14),
        })[0]
        self.assertIn("member_locked_by_id", copied_values)
        self.assertIn("member_locked_at", copied_values)
        with self.assertRaises(AccessError):
            distribution_model.create(copied_values)

    def test_entitlement_operator_surface_is_manager_only(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        manager_group = self.env.ref("csa_core.group_csa_manager")
        self.assertEqual(self.env.ref("csa_distribution.menu_csa_entitlement_operator").group_ids, manager_group)
        self.assertEqual(self.env.ref("csa_distribution.action_csa_entitlement_operator").group_ids, manager_group)
        with self.assertRaises(AccessError):
            self._as_csa_user(entitlement).read(["membership_id"])
        with self.assertRaises(AccessError):
            self._as_csa_user(self.env["csa.entitlement"]).search([])

    def test_entitlement_identity_pointers_require_authorized_action(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        manager_entitlement = self._as_manager(entitlement)
        for values in (
            {"drop_site_id": self.alternate_site.id},
            {"membership_id": self.membership.id},
            {"distribution_id": self.second_distribution.id},
        ):
            with self.assertRaises(AccessError):
                manager_entitlement.write(values)

        self._as_manager(self.first_distribution).action_lock_members()
        with self.assertRaises(AccessError):
            manager_entitlement.write({"drop_site_id": self.alternate_site.id})
        with self.assertRaises(ValidationError):
            manager_entitlement.action_set_drop_site_override(
                self.alternate_site, "Too late after member lock"
            )

    def test_effective_drop_site_requires_authorized_action_before_and_after_member_lock(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        manager_entitlement = self._as_manager(entitlement)

        with self.assertRaises(AccessError):
            manager_entitlement.write({"effective_drop_site_id": self.alternate_site.id})

        manager_entitlement.action_set_drop_site_override(
            self.alternate_site, "Member travel exception"
        )
        self.assertEqual(entitlement.effective_drop_site_id, self.alternate_site)
        audit = self.env["csa.drop.site.override.audit"].sudo().search([
            ("entitlement_id", "=", entitlement.id),
        ])
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit.reason, "Member travel exception")
        self.assertEqual(audit.changed_by_id, self.manager)
        self.assertTrue(audit.changed_at)

        self._as_manager(self.first_distribution).action_lock_members()
        with self.assertRaises(AccessError):
            manager_entitlement.write({"effective_drop_site_id": self.default_site.id})

    def test_manager_cannot_bypass_states_or_drop_site_override_audit(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        with self.assertRaises(AccessError):
            self._as_manager(self.first_distribution).write({"state": "completed"})
        with self.assertRaises(AccessError):
            self._as_manager(entitlement).write({"state": "delivered"})
        with self.assertRaises(AccessError):
            self._as_manager(entitlement).write({
                "drop_site_override_id": self.alternate_site.id,
                "drop_site_override_reason": "Forged generic write",
            })
        with self.assertRaises(AccessError):
            self._as_manager(self.env["csa.entitlement"]).create({
                "membership_id": self.membership.id,
                "distribution_id": self.first_distribution.id,
                "drop_site_id": self.default_site.id,
                "drop_site_override_id": self.alternate_site.id,
            })

        manager_entitlement = self._as_manager(entitlement)
        manager_entitlement.action_set_drop_site_override(
            self.alternate_site, "Member travel exception"
        )
        manager_entitlement.action_set_drop_site_override(
            self.second_alternate_site, "Venue closure"
        )
        self.assertEqual(entitlement.effective_drop_site_id, self.second_alternate_site)
        audits = self.env["csa.drop.site.override.audit"].sudo().search([
            ("entitlement_id", "=", entitlement.id),
        ], order="id")
        self.assertEqual(len(audits), 2)
        self.assertEqual(audits[:1].reason, "Member travel exception")
        self.assertEqual(audits[-1:].reason, "Venue closure")
        self.assertEqual(audits[-1:].changed_by_id, self.manager)
        self.assertTrue(audits[-1:].changed_at)
        with self.assertRaises(AccessError):
            self._as_manager(entitlement).write({"drop_site_override_id": False})
        with self.assertRaises(AccessError):
            self._as_manager(audits).write({"reason": "Tampered"})

        self._as_manager(self.first_distribution).action_lock_members()
        self.assertEqual(self.first_distribution.state, "member_locked")
        with self.assertRaises(ValidationError):
            manager_entitlement.action_set_drop_site_override(
                self.default_site, "Too late"
            )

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
        delivered._write_authorized({"state": "delivered"})
        self._as_manager(self.membership).action_cancel()
        self.assertEqual(delivered.state, "delivered")
        self.assertEqual(pending.state, "cancelled")

    def test_manager_skip_is_append_only_idempotent_and_excludes_allocation(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        manager_entitlement = self._as_manager(entitlement)

        first_event = manager_entitlement.action_accept_skip("member_request", "Out of town")
        repeated_event = manager_entitlement.action_accept_skip("member_request", "Out of town")

        self.assertEqual(first_event, repeated_event)
        self.assertEqual(entitlement.state, "skipped")
        self.assertFalse(self.env["csa.entitlement"].search([
            ("id", "=", entitlement.id),
            ("state", "in", ["scheduled", "ready"]),
        ]))
        with self.assertRaises(AccessError):
            self._as_manager(entitlement).write({"state": "skipped"})
        with self.assertRaises(AccessError):
            self._as_manager(self.env["csa.entitlement.operator.event"]).create({})

    def test_skip_is_rejected_after_member_lock_or_fulfillment(self):
        self.membership._generate_entitlements()
        entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", self.membership.id),
            ("distribution_id", "=", self.first_distribution.id),
        ])
        self._as_manager(self.first_distribution).action_lock_members()
        with self.assertRaises(ValidationError):
            self._as_manager(entitlement).action_accept_skip("member_request", "Too late")

    def test_disposition_reversal_and_conflicting_retry_fail_closed(self):
        self.membership._generate_entitlements()
        entitlement = self.env['csa.entitlement'].search([
            ('membership_id', '=', self.membership.id),
            ('distribution_id', '=', self.first_distribution.id),
        ])
        manager_entitlement = self._as_manager(entitlement)
        skipped = manager_entitlement.action_accept_skip('member_request', 'Out of town')
        with self.assertRaises(ValidationError):
            manager_entitlement.action_accept_skip('farm_decision', 'Different evidence')
        reversal = manager_entitlement.action_reverse_disposition('request_withdrawn')
        self.assertEqual(entitlement.state, 'scheduled')
        self.assertEqual(reversal.reverses_event_id, skipped)
        self.assertEqual(skipped.reversed_by_id, reversal)
        repeated_reversal = manager_entitlement.action_reverse_disposition('request_withdrawn')
        self.assertEqual(repeated_reversal, reversal)
        with self.assertRaises(ValidationError):
            manager_entitlement.action_reverse_disposition('operator_error')
        donation = manager_entitlement.action_accept_donation_intent('farm_decision')
        self.assertEqual(entitlement.state, 'donation_intent')
        self.assertEqual(donation.event_type, 'donation_intent_accepted')
