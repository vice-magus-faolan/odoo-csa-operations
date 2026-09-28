from datetime import date

from odoo.exceptions import AccessError, ValidationError
from odoo.tests.common import TransactionCase


class TestCsaStock(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.uom = self.env.ref("uom.product_uom_kgm")
        self.gram = self.env.ref("uom.product_uom_gram")
        self.season = self.env["csa.season"].create({
            "name": "Stock", "date_start": date.today(), "date_end": date.today(),
        })
        self.site_a = self.env["csa.drop.site"].create({"name": "Site A"})
        self.site_b = self.env["csa.drop.site"].create({"name": "Site B"})
        self.plan_a = self.env["csa.share.plan"].create({
            "name": "Plan A", "season_id": self.season.id, "default_drop_site_id": self.site_a.id,
        })
        self.plan_b = self.env["csa.share.plan"].create({
            "name": "Plan B", "season_id": self.season.id, "default_drop_site_id": self.site_b.id,
        })
        self.distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id, "distribution_date": date.today(),
        })
        self.distribution.action_open()
        self.members = []
        for number, plan in enumerate((self.plan_a, self.plan_a, self.plan_b), start=1):
            partner = self.env["res.partner"].create({"name": f"Member {number}"})
            self.members.append(partner)
            membership = self.env["csa.membership"].create({
                "partner_id": partner.id, "share_plan_id": plan.id,
            })
            membership._generate_entitlements()
        self.distribution.action_lock_members()
        self.carrot = self.env["product.template"].create({
            "name": "Carrot", "uom_id": self.uom.id, "is_storable": True, "tracking": "lot",
        }).product_variant_id
        self.tomato = self.env["product.template"].create({
            "name": "Tomato", "uom_id": self.uom.id, "is_storable": True, "tracking": "lot",
        }).product_variant_id
        self.carrot_lot = self.env["stock.lot"].create({
            "name": "Carrot Lot A", "product_id": self.carrot.id, "company_id": self.company.id,
        })
        self.tomato_lot = self.env["stock.lot"].create({
            "name": "Tomato Lot B", "product_id": self.tomato.id, "company_id": self.company.id,
        })
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        stock_group = self.env.ref("stock.group_stock_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Stock Manager", "login": "stock-manager", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, manager_group.id, stock_group.id])],
        })
        self.operator = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Warehouse Operator", "login": "warehouse-operator", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, stock_group.id])],
        })
        self.source_location = self.env["stock.warehouse"].search([
            ("company_id", "=", self.company.id),
        ], limit=1).lot_stock_id

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def _add_stock(self, product, lot, quantity):
        self.env["stock.quant"]._update_available_quantity(
            product, self.source_location, quantity, lot_id=lot,
        )

    def _approved_allocation(self, outputs):
        allocation = self.env["csa.allocation"].create({"distribution_id": self.distribution.id})
        availability_by_product = {}
        for product, lot, plan, quantity in outputs:
            availability = availability_by_product.get(product)
            if not availability:
                availability = self.env["csa.harvest.availability.line"].create({
                    "allocation_id": allocation.id, "product_id": product.id, "lot_id": lot.id,
                    "quantity": 100, "product_uom_id": self.uom.id,
                })
                availability_by_product[product] = availability
            self.env["csa.allocation.line"].create({
                "allocation_id": allocation.id, "availability_line_id": availability.id,
                "share_plan_id": plan.id, "quantity": quantity, "product_uom_id": self.uom.id,
            })
        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()
        return allocation

    def _fulfillments(self, allocation):
        return self.env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)])

    def test_three_members_two_sites_stock_batches_retries_and_lot_recall(self):
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 2),
            (self.carrot, self.carrot_lot, self.plan_b, 1),
            (self.tomato, self.tomato_lot, self.plan_a, 1),
        ])
        self._as_manager(allocation).action_generate_stock_fulfillment()
        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self._fulfillments(allocation)
        self.assertEqual(len(fulfillments), 3)
        self.assertEqual(len(self.env["csa.drop.site.batch"].search([
            ("allocation_id", "=", allocation.id),
        ])), 2)
        demand = {self.carrot: 0.0, self.tomato: 0.0}
        for move in fulfillments.picking_id.move_ids:
            demand[move.product_id] += move.product_uom_qty
        self.assertEqual(demand, {self.carrot: 5.0, self.tomato: 2.0})
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.carrot_lot)), set(self.members))
        self.assertEqual(set(fulfillments._recallable_partners_for_lot(self.tomato_lot)), set(self.members[:2]))
        self.assertEqual(len(self.env["csa.dispatch.roster.line"].search([
            ("allocation_id", "=", allocation.id),
        ])), 3)
        self.assertTrue(all(fulfillment.reservation_state == "zero" for fulfillment in fulfillments))
        self.assertTrue(all(move.quantity == 0 for move in fulfillments.picking_id.move_ids))

    def test_full_native_reservation_creates_demand_without_done_quantities(self):
        self._add_stock(self.carrot, self.carrot_lot, 4)
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 2),
        ])

        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self._fulfillments(allocation)
        reservations = fulfillments.reservation_ids
        self.assertEqual(len(fulfillments), 2)
        self.assertTrue(all(fulfillment.reservation_state == "full" for fulfillment in fulfillments))
        self.assertTrue(all(fulfillment.custody_state == "ready_for_pack" for fulfillment in fulfillments))
        self.assertTrue(all(reservation.state == "full" for reservation in reservations))
        self.assertTrue(all(reservation.required_quantity == 2 for reservation in reservations))
        self.assertTrue(all(reservation.reserved_quantity == 2 for reservation in reservations))
        self.assertTrue(all(move.quantity == 2 for move in fulfillments.picking_id.move_ids))
        self.assertTrue(all(move.state == "assigned" for move in fulfillments.picking_id.move_ids))
        self.assertTrue(all(picking.state != "done" for picking in fulfillments.picking_id))
        shortages = self.env["csa.stock.shortage"].search([("fulfillment_id", "in", fulfillments.ids)])
        self.assertEqual(len(shortages), 2)
        self.assertTrue(all(shortage.state == "resolved" and shortage.quantity == 0 for shortage in shortages))

    def test_partial_and_zero_shortages_converge_after_replenishment_without_duplicates(self):
        self._add_stock(self.carrot, self.carrot_lot, 1)
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 2),
        ])

        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self._fulfillments(allocation)
        reservations = fulfillments.reservation_ids
        shortages = self.env["csa.stock.shortage"].search([("fulfillment_id", "in", fulfillments.ids)])
        self.assertEqual({reservation.state for reservation in reservations}, {"partial", "zero"})
        self.assertEqual({fulfillment.reservation_state for fulfillment in fulfillments}, {"partial", "zero"})
        self.assertTrue(all(shortage.state == "awaiting_stock" for shortage in shortages))
        original_ids = (fulfillments.ids, reservations.ids, shortages.ids)

        self._add_stock(self.carrot, self.carrot_lot, 3)
        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments.invalidate_recordset()
        reservations.invalidate_recordset()
        shortages.invalidate_recordset()
        self.assertEqual((fulfillments.ids, reservations.ids, shortages.ids), original_ids)
        self.assertTrue(all(fulfillment.reservation_state == "full" for fulfillment in fulfillments))
        self.assertTrue(all(reservation.state == "full" for reservation in reservations))
        self.assertTrue(all(shortage.state == "resolved" and shortage.quantity == 0 for shortage in shortages))
        self.assertEqual(len(self.env["stock.picking"].search([("id", "in", fulfillments.picking_id.ids)])), 2)

    def test_zero_reservation_remains_explicit_and_does_not_validate_stock(self):
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 1),
        ])

        self._as_manager(allocation).action_generate_stock_fulfillment()

        fulfillments = self._fulfillments(allocation)
        self.assertTrue(all(fulfillment.reservation_state == "zero" for fulfillment in fulfillments))
        self.assertTrue(all(fulfillment.custody_state == "reservation_blocked" for fulfillment in fulfillments))
        self.assertTrue(all(move.quantity == 0 and move.state != "done" for move in fulfillments.picking_id.move_ids))
        self.assertTrue(all(shortage.quantity == 1 and shortage.state == "awaiting_stock" for shortage in self.env[
            "csa.stock.shortage"
        ].search([("fulfillment_id", "in", fulfillments.ids)])))

    def test_wrong_lot_reservation_rolls_back_generated_csa_and_native_records(self):
        wrong_lot = self.env["stock.lot"].create({
            "name": "Wrong Carrot Lot", "product_id": self.carrot.id, "company_id": self.company.id,
        })
        self._add_stock(self.carrot, wrong_lot, 2)
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 1),
        ])

        with self.assertRaises(ValidationError):
            self._as_manager(allocation).action_generate_stock_fulfillment()

        self.assertFalse(self._fulfillments(allocation))
        self.assertFalse(self.env["csa.stock.reservation"].search([]))
        self.assertFalse(self.env["csa.stock.shortage"].search([]))
        self.assertEqual(allocation.state, "approved")
        self.assertEqual(self.distribution.state, "member_locked")

    def test_custody_events_are_guarded_append_only_and_retry_safe(self):
        self._add_stock(self.carrot, self.carrot_lot, 4)
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 2),
        ])
        self._as_manager(allocation).action_generate_stock_fulfillment()
        fulfillment = self._fulfillments(allocation)[:1]
        manager_fulfillment = self._as_manager(fulfillment)

        with self.assertRaises(AccessError):
            fulfillment.with_user(self.operator).action_record_packed()
        manager_fulfillment.action_record_packed()
        manager_fulfillment.action_record_packed()
        manager_fulfillment.action_record_dispatched()
        manager_fulfillment.action_record_site_received()

        events = self.env["csa.stock.custody.event"].search([("fulfillment_id", "=", fulfillment.id)])
        self.assertEqual(events.mapped("event_type"), ["packed", "dispatched", "site_received"])
        self.assertEqual(fulfillment.custody_state, "site_received")
        with self.assertRaises(AccessError):
            self._as_manager(events).write({"event_type": "cancelled"})
        with self.assertRaises(AccessError):
            self._as_manager(self.env["csa.stock.custody.event"]).create({})

    def test_generic_stock_projection_mutation_and_forged_context_are_denied(self):
        allocation = self._approved_allocation([
            (self.carrot, self.carrot_lot, self.plan_a, 1),
        ])
        self._as_manager(allocation).action_generate_stock_fulfillment()
        fulfillment = self._fulfillments(allocation)[:1]
        reservation = fulfillment.reservation_ids[:1]
        shortage = self.env["csa.stock.shortage"].search([("fulfillment_id", "=", fulfillment.id)])

        with self.assertRaises(AccessError):
            self._as_manager(fulfillment).write({"reservation_state": "full"})
        with self.assertRaises(AccessError):
            self._as_manager(reservation).write({"reserved_quantity": 1})
        with self.assertRaises(AccessError):
            self._as_manager(shortage).write({"quantity": 0})
        with self.assertRaises(AccessError):
            self._as_manager(self.env["csa.stock.reservation"]).with_context(
                default_fulfillment_id=fulfillment.id,
                default_allocation_line_id=reservation.allocation_line_id.id,
            ).create({})

    def _legacy_cycle1_fulfillment(self, move_line_quantity):
        legacy_product = self.env["product.template"].create({
            "name": "Legacy Carrot", "uom_id": self.uom.id, "tracking": "lot",
        }).product_variant_id
        legacy_lot = self.env["stock.lot"].create({
            "name": "Legacy Carrot Lot", "product_id": legacy_product.id,
            "company_id": self.company.id,
        })
        allocation = self._approved_allocation([
            (legacy_product, legacy_lot, self.plan_a, 1),
        ])
        entitlement = self.env["csa.entitlement"].search([
            ("distribution_id", "=", self.distribution.id),
            ("membership_id.share_plan_id", "=", self.plan_a.id),
        ], limit=1)
        picking_type = self.env["stock.picking.type"].search([
            ("company_id", "=", self.company.id), ("code", "=", "outgoing"),
        ], limit=1)
        picking = self.env["stock.picking"].create({
            "picking_type_id": picking_type.id,
            "partner_id": entitlement.membership_id.partner_id.id,
            "location_id": picking_type.default_location_src_id.id,
            "location_dest_id": picking_type.default_location_dest_id.id,
        })
        move = self.env["stock.move"].create({
            "picking_id": picking.id, "product_id": legacy_product.id, "product_uom_qty": 1,
            "product_uom": self.uom.id, "location_id": picking.location_id.id,
            "location_dest_id": picking.location_dest_id.id,
        })
        move_line = self.env["stock.move.line"].create({
            "move_id": move.id, "picking_id": picking.id, "product_id": legacy_product.id,
            "product_uom_id": self.uom.id, "location_id": picking.location_id.id,
            "location_dest_id": picking.location_dest_id.id, "lot_id": legacy_lot.id,
            "quantity": move_line_quantity,
        })
        fulfillment = self.env["csa.stock.fulfillment"]._create_from_stock_generation({
            "allocation_id": allocation.id, "entitlement_id": entitlement.id,
            "drop_site_id": self.site_a.id, "picking_id": picking.id,
        })
        allocation._write_authorized({"state": "fulfilled"})
        self.distribution.action_freeze_operations()
        return allocation, fulfillment, move, move_line

    def test_safe_cycle1_prefilled_move_line_normalizes_before_assignment(self):
        allocation, fulfillment, move, legacy_move_line = self._legacy_cycle1_fulfillment(1)

        self._as_manager(allocation).action_generate_stock_fulfillment()

        self.assertEqual(len(fulfillment.reservation_ids), 1)
        self.assertEqual(fulfillment.reservation_state, "full")
        self.assertNotIn(legacy_move_line.id, move.move_line_ids.ids)
        self.assertEqual(move.quantity, 1)

    def test_ambiguous_cycle1_prefilled_move_line_fails_closed_without_mutation(self):
        allocation, fulfillment, move, move_line = self._legacy_cycle1_fulfillment(0.5)

        with self.assertRaises(ValidationError):
            self._as_manager(allocation).action_generate_stock_fulfillment()

        self.assertEqual(allocation.state, "fulfilled")
        self.assertFalse(fulfillment.reservation_ids)
        self.assertEqual(move.move_line_ids, move_line)
        self.assertEqual(move_line.quantity, 0.5)

    def test_approval_and_stock_moves_convert_grams_to_product_uom(self):
        allocation = self.env["csa.allocation"].create({"distribution_id": self.distribution.id})
        carrot = self.env["csa.harvest.availability.line"].create({
            "allocation_id": allocation.id, "product_id": self.carrot.id,
            "lot_id": self.carrot_lot.id, "quantity": 1, "product_uom_id": self.uom.id,
        })
        self.env["csa.allocation.line"].create({
            "allocation_id": allocation.id, "availability_line_id": carrot.id,
            "share_plan_id": self.plan_a.id, "quantity": 500, "product_uom_id": self.gram.id,
        })

        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()
        self._as_manager(allocation).action_generate_stock_fulfillment()

        carrot_moves = self.env["stock.move"].search([
            ("picking_id", "in", self._fulfillments(allocation).picking_id.ids),
            ("product_id", "=", self.carrot.id),
        ])
        self.assertEqual(len(carrot_moves), 2)
        self.assertTrue(all(move.product_uom == self.uom for move in carrot_moves))
        self.assertEqual(sum(carrot_moves.mapped("product_uom_qty")), 1.0)
        self.assertTrue(all(move.product_uom_qty == 0.5 for move in carrot_moves))

    def test_company_record_rules_hide_other_fulfillment_batch_and_roster(self):
        other_company = self.env["res.company"].create({"name": "Other Farm"})
        other_warehouse = self.env["stock.warehouse"].create({
            "name": "Other Warehouse", "code": "OTHER", "company_id": other_company.id,
        })
        other_site = self.env["csa.drop.site"].create({
            "name": "Other Site", "company_id": other_company.id,
        })
        other_season = self.env["csa.season"].create({
            "name": "Other Season", "company_id": other_company.id,
            "date_start": date.today(), "date_end": date.today(),
        })
        other_plan = self.env["csa.share.plan"].create({
            "name": "Other Plan", "season_id": other_season.id,
            "default_drop_site_id": other_site.id,
        })
        other_distribution = self.env["csa.distribution"].create({
            "season_id": other_season.id, "distribution_date": date.today(),
        })
        other_distribution.action_open()
        other_partner = self.env["res.partner"].create({"name": "Other Member"})
        other_membership = self.env["csa.membership"].create({
            "partner_id": other_partner.id, "share_plan_id": other_plan.id,
        })
        other_membership._generate_entitlements()
        other_distribution.action_lock_members()
        other_allocation = self.env["csa.allocation"].create({
            "distribution_id": other_distribution.id,
        })
        other_allocation._write_authorized({"state": "approved"})
        other_entitlement = self.env["csa.entitlement"].search([
            ("membership_id", "=", other_membership.id),
            ("distribution_id", "=", other_distribution.id),
        ])
        other_picking = self.env["stock.picking"].create({
            "picking_type_id": other_warehouse.out_type_id.id,
            "partner_id": other_partner.id,
            "location_id": other_warehouse.lot_stock_id.id,
            "location_dest_id": other_warehouse.wh_output_stock_loc_id.id,
        })
        other_fulfillment = self.env["csa.stock.fulfillment"]._create_from_stock_generation({
            "allocation_id": other_allocation.id, "entitlement_id": other_entitlement.id,
            "drop_site_id": other_site.id, "picking_id": other_picking.id,
        })
        other_batch = self.env["stock.picking.batch"].with_company(other_company).create({
            "picking_type_id": other_warehouse.out_type_id.id,
        })
        other_drop_site_batch = self.env["csa.drop.site.batch"]._create_from_stock_generation({
            "allocation_id": other_allocation.id, "drop_site_id": other_site.id,
            "batch_id": other_batch.id, "manifest_revision": 1,
        })
        self.env["csa.dispatch.roster.line"]._create_from_stock_generation_for_allocation(other_allocation)

        records = {
            "csa.stock.fulfillment": other_fulfillment,
            "csa.drop.site.batch": other_drop_site_batch,
            "csa.dispatch.roster.line": self.env["csa.dispatch.roster.line"].search([
                ("entitlement_id", "=", other_entitlement.id),
            ]),
        }
        for model_name, record in records.items():
            restricted_model = self._as_manager(self.env[model_name])
            self.assertFalse(restricted_model.search([("id", "=", record.id)]))
            with self.assertRaises(AccessError):
                restricted_model.browse(record.id).read(["id"])
