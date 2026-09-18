from datetime import date

from odoo.tests.common import TransactionCase


class TestCsaStock(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.uom = self.env.ref("uom.product_uom_kgm")
        self.season = self.env["csa.season"].create({"name": "Stock", "date_start": date.today(), "date_end": date.today()})
        self.site_a = self.env["csa.drop.site"].create({"name": "Site A"})
        self.site_b = self.env["csa.drop.site"].create({"name": "Site B"})
        self.plan_a = self.env["csa.share.plan"].create({"name": "Plan A", "season_id": self.season.id, "default_drop_site_id": self.site_a.id})
        self.plan_b = self.env["csa.share.plan"].create({"name": "Plan B", "season_id": self.season.id, "default_drop_site_id": self.site_b.id})
        self.distribution = self.env["csa.distribution"].create({"season_id": self.season.id, "distribution_date": date.today()})
        self.distribution.action_open()
        self.members = []
        for number, plan in enumerate((self.plan_a, self.plan_a, self.plan_b), start=1):
            partner = self.env["res.partner"].create({"name": f"Member {number}"})
            self.members.append(partner)
            membership = self.env["csa.membership"].create({"partner_id": partner.id, "share_plan_id": plan.id})
            membership._generate_entitlements()
        self.distribution.action_lock_members()
        self.carrot = self.env["product.template"].create({"name": "Carrot", "uom_id": self.uom.id}).product_variant_id
        self.tomato = self.env["product.template"].create({"name": "Tomato", "uom_id": self.uom.id}).product_variant_id
        self.carrot_lot = self.env["stock.lot"].create({"name": "Carrot Lot A", "product_id": self.carrot.id, "company_id": self.company.id})
        self.tomato_lot = self.env["stock.lot"].create({"name": "Tomato Lot B", "product_id": self.tomato.id, "company_id": self.company.id})
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        stock_group = self.env.ref("stock.group_stock_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({"name": "Stock Manager", "login": "stock-manager", "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])], "group_ids": [(6, 0, [internal_group.id, manager_group.id, stock_group.id])]} )

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def test_three_members_two_sites_stock_batches_retries_and_lot_recall(self):
        allocation = self.env["csa.allocation"].create({"distribution_id": self.distribution.id})
        carrot = self.env["csa.harvest.availability.line"].create({"allocation_id": allocation.id, "product_id": self.carrot.id, "lot_id": self.carrot_lot.id, "quantity": 5, "product_uom_id": self.uom.id})
        tomato = self.env["csa.harvest.availability.line"].create({"allocation_id": allocation.id, "product_id": self.tomato.id, "lot_id": self.tomato_lot.id, "quantity": 2, "product_uom_id": self.uom.id})
        lines = self.env["csa.allocation.line"]
        for availability, plan, quantity in ((carrot, self.plan_a, 2), (carrot, self.plan_b, 1), (tomato, self.plan_a, 1)):
            lines |= self.env["csa.allocation.line"].create({"allocation_id": allocation.id, "availability_line_id": availability.id, "share_plan_id": plan.id, "quantity": quantity, "product_uom_id": self.uom.id})
        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()
        self._as_manager(allocation).action_generate_stock_fulfillment()
        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self.env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)])
        self.assertEqual(len(fulfillments), 3)
        self.assertEqual(len(self.env["csa.drop.site.batch"].search([("allocation_id", "=", allocation.id)])), 2)
        demand = {self.carrot: 0.0, self.tomato: 0.0}
        for move in fulfillments.picking_id.move_ids:
            demand[move.product_id] += move.product_uom_qty
        self.assertEqual(demand, {self.carrot: 5.0, self.tomato: 2.0})
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.carrot_lot)), set(self.members))
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.tomato_lot)), set(self.members[:2]))
        self.assertEqual(len(self.env["csa.dispatch.roster.line"].search([("allocation_id", "=", allocation.id)])), 3)
