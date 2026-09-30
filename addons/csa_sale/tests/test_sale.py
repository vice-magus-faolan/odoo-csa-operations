from datetime import date, timedelta

from odoo import SUPERUSER_ID
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestCsaSale(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.partner = self.env["res.partner"].create({"name": "CSA Buyer"})
        self.season = self.env["csa.season"].create({
            "name": "Spring", "company_id": self.company.id,
            "date_start": date.today(), "date_end": date.today() + timedelta(days=14),
        })
        self.site = self.env["csa.drop.site"].create({
            "name": "Pickup", "company_id": self.company.id,
        })
        self.distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id, "distribution_date": date.today(),
        })
        self.distribution.action_open()
        self.plan_one, self.product_one = self._make_plan_product("Vegetable")
        self.plan_two, self.product_two = self._make_plan_product("Fruit")
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "CSA Sale Manager", "login": "csa-sale-manager",
            "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, manager_group.id])],
        })

    def _make_plan_product(self, name):
        plan = self.env["csa.share.plan"].create({
            "name": name, "season_id": self.season.id,
            "default_drop_site_id": self.site.id,
        })
        product = self.env["product.product"].create({
            "name": name, "list_price": 25.0, "company_id": self.company.id,
            "csa_share_plan_id": plan.id,
        })
        return plan, product

    def _order_with_lines(self, products):
        return self.env["sale.order"].create({
            "partner_id": self.partner.id,
            "order_line": [(0, 0, {
                "product_id": product.id, "product_uom_qty": quantity,
                "price_unit": product.list_price,
            }) for product, quantity in products],
        })

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(
            allowed_company_ids=[self.company.id]
        )

    def _membership_values(self, partner=None, plan=None):
        plan = plan or self.plan_one
        return {
            "partner_id": (partner or self.partner).id,
            "share_plan_id": plan.id,
            "drop_site_id": plan.default_drop_site_id.id,
        }

    def _create_legacy_source_membership(self, values):
        return self.env["csa.membership"].with_user(SUPERUSER_ID).with_context(
            _csa_sale_authorized_source_assignment=True
        ).create(values)

    def test_confirmation_creates_one_membership_per_relevant_line_and_retries(self):
        order = self._order_with_lines([
            (self.product_one, 1), (self.product_two, 1),
        ])
        order.action_confirm()
        memberships = self.env["csa.membership"].search([
            ("source_sale_order_id", "=", order.id),
        ])
        self.assertEqual(len(memberships), 2)
        self.assertEqual(set(memberships.mapped("share_plan_id")), {self.plan_one, self.plan_two})
        self.assertEqual(sum(memberships.mapped("entitlement_count")), 2)
        membership_model = self.env["csa.membership"]
        for line in order.order_line:
            membership_model._create_from_sale_line(line)
        self.assertEqual(self.env["csa.membership"].search_count([
            ("source_sale_order_id", "=", order.id),
        ]), 2)

    def test_confirmation_rejects_preexisting_membership_with_wrong_partner_or_plan(self):
        order = self._order_with_lines([(self.product_one, 1)])
        line = order.order_line
        forged_membership = self._create_legacy_source_membership({
            **self._membership_values(
                partner=self.env["res.partner"].create({"name": "Forged Member"}),
                plan=self.plan_two,
            ),
            "source_sale_line_id": line.id,
        })

        self.assertEqual(forged_membership.entitlement_count, 0)
        with self.assertRaises(ValidationError):
            order.action_confirm()
        self.assertEqual(forged_membership.entitlement_count, 0)

    def test_manager_cannot_create_source_sale_line_via_values_or_context_default(self):
        line = self._order_with_lines([(self.product_one, 1)]).order_line
        membership_model = self._as_manager(self.env["csa.membership"])
        source_values = {
            **self._membership_values(),
            "source_sale_line_id": line.id,
        }

        with self.assertRaises(AccessError):
            membership_model.create(source_values)
        with self.assertRaises(AccessError):
            membership_model.with_context(
                default_source_sale_line_id=line.id,
                _csa_sale_authorized_source_assignment=True,
            ).default_get(["source_sale_line_id"])
        with self.assertRaises(AccessError):
            membership_model.with_context(
                default_source_sale_line_id=line.id,
                _csa_sale_authorized_source_assignment=True,
            ).create(self._membership_values())

    def test_manager_cannot_rebind_source_sale_line(self):
        line = self._order_with_lines([(self.product_one, 1)]).order_line
        membership = self.env["csa.membership"].create(self._membership_values())

        with self.assertRaises(AccessError):
            self._as_manager(membership).write({"source_sale_line_id": line.id})

    def test_confirmation_rejects_multi_quantity_share_line(self):
        order = self._order_with_lines([(self.product_one, 2)])
        with self.assertRaises(ValidationError):
            order.action_confirm()
