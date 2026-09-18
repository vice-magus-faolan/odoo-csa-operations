from datetime import date, timedelta

from odoo.exceptions import ValidationError
from odoo.tests.common import TransactionCase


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

    def test_confirmation_rejects_multi_quantity_share_line(self):
        order = self._order_with_lines([(self.product_one, 2)])
        with self.assertRaises(ValidationError):
            order.action_confirm()
