from collections import defaultdict

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools.float_utils import float_compare, float_is_zero


class CsaHarvestAvailabilityLine(models.Model):
    _inherit = "csa.harvest.availability.line"

    lot_id = fields.Many2one("stock.lot", required=True, ondelete="restrict", check_company=True)

    @api.constrains("lot_id", "product_id")
    def _check_lot_product(self):
        for line in self:
            if line.lot_id.product_id != line.product_id:
                raise ValidationError(_("Harvest availability lot must match its product."))


class CsaAllocation(models.Model):
    _inherit = "csa.allocation"

    def action_generate_stock_fulfillment(self):
        self._require_stock_operations_authority()
        for allocation in self:
            allocation._generate_or_retry_stock_fulfillment()
        return True

    def _require_stock_operations_authority(self):
        self._require_manager_authority()
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("CSA stock operations require native Inventory User authority."))

    def _generate_or_retry_stock_fulfillment(self):
        self.ensure_one()
        if self.state == "approved":
            self._generate_stock_fulfillment()
            self._write_authorized({"state": "fulfilled"})
            self.distribution_id.action_freeze_operations()
        elif self.state != "fulfilled":
            raise ValidationError(_("Only approved or generated allocations can reserve stock."))
        self._assign_and_observe_stock_reservations()

    def _generate_stock_fulfillment(self):
        self.ensure_one()
        fulfillment_model = self.env["csa.stock.fulfillment"]
        reservation_model = self.env["csa.stock.reservation"]
        pickings_by_site = defaultdict(lambda: self.env["stock.picking"])
        picking_type = self._outgoing_picking_type()
        for entitlement in self._eligible_entitlements():
            allocation_lines = self.line_ids.filtered(
                lambda item: item.share_plan_id == entitlement.membership_id.share_plan_id
            )
            if not allocation_lines:
                continue
            fulfillment = fulfillment_model.search([("entitlement_id", "=", entitlement.id)], limit=1)
            if fulfillment:
                pickings_by_site[entitlement.effective_drop_site_id] |= fulfillment.picking_id
                continue
            picking = self.env["stock.picking"].create(self._picking_values(picking_type, entitlement))
            fulfillment = fulfillment_model._create_from_stock_generation({
                "allocation_id": self.id,
                "entitlement_id": entitlement.id,
                "drop_site_id": entitlement.effective_drop_site_id.id,
                "picking_id": picking.id,
            })
            for line in allocation_lines:
                move = self.env["stock.move"].create(self._move_values(picking, line))
                reservation_model._create_from_stock_generation({
                    "fulfillment_id": fulfillment.id,
                    "allocation_line_id": line.id,
                    "move_id": move.id,
                })
            pickings_by_site[entitlement.effective_drop_site_id] |= picking
        self._generate_site_batches(pickings_by_site, picking_type)
        self.env["csa.dispatch.roster.line"]._create_from_stock_generation_for_allocation(self)

    def _outgoing_picking_type(self):
        picking_type = self.env["stock.picking.type"].search([
            ("company_id", "=", self.company_id.id),
            ("code", "=", "outgoing"),
        ], limit=1)
        if not picking_type:
            raise ValidationError(_("A native outgoing picking type is required for CSA fulfillment."))
        return picking_type

    def _picking_values(self, picking_type, entitlement):
        return {
            "picking_type_id": picking_type.id,
            "partner_id": entitlement.membership_id.partner_id.id,
            "location_id": picking_type.default_location_src_id.id,
            "location_dest_id": picking_type.default_location_dest_id.id,
            "scheduled_date": self.distribution_date,
            "origin": f"CSA allocation {self.id}",
        }

    def _move_values(self, picking, allocation_line):
        quantity = allocation_line.product_uom_id._compute_quantity(
            allocation_line.quantity, allocation_line.product_id.uom_id
        )
        return {
            "picking_id": picking.id,
            "product_id": allocation_line.product_id.id,
            "product_uom_qty": quantity,
            "product_uom": allocation_line.product_id.uom_id.id,
            "location_id": picking.location_id.id,
            "location_dest_id": picking.location_dest_id.id,
        }

    def _generate_site_batches(self, pickings_by_site, picking_type):
        batch_model = self.env["csa.drop.site.batch"]
        for site, pickings in pickings_by_site.items():
            batch = batch_model.search([
                ("allocation_id", "=", self.id),
                ("drop_site_id", "=", site.id),
            ], limit=1)
            if not batch:
                native_batch = self.env["stock.picking.batch"].create({
                    "picking_type_id": pickings[:1].picking_type_id.id or picking_type.id,
                    "picking_ids": [fields.Command.set(pickings.ids)],
                })
                batch_model._create_from_stock_generation({
                    "allocation_id": self.id,
                    "drop_site_id": site.id,
                    "batch_id": native_batch.id,
                    "manifest_revision": 1,
                })

    def _assign_and_observe_stock_reservations(self):
        self.ensure_one()
        fulfillments = self.env["csa.stock.fulfillment"].search([
            ("allocation_id", "=", self.id),
            ("custody_state", "not in", ["dispatched", "site_received", "member_handed_off", "cancelled", "needs_reconciliation"]),
        ])
        fulfillments._normalize_legacy_demand_only()
        pickings = fulfillments.picking_id.filtered(
            lambda picking: picking.state not in ("cancel", "done")
        )
        if pickings:
            pickings.action_confirm()
            pickings.action_assign()
        fulfillments._observe_native_reservation()


class CsaDistribution(models.Model):
    _inherit = "csa.distribution"

    def _require_stock_operations_authority(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can complete stock-backed distributions."))
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("CSA stock operations require native Inventory User authority."))

    def action_start(self):
        self._require_stock_operations_authority()
        fulfillment_model = self.env["csa.stock.fulfillment"]
        for distribution in self:
            dispatched = fulfillment_model.search_count([
                ("allocation_id.distribution_id", "=", distribution.id),
                ("custody_state", "=", "dispatched"),
            ])
            if not dispatched:
                raise ValidationError(_("A stock-backed distribution starts only after an authorized dispatch."))
        return super().action_start()

    def action_complete(self):
        self._require_stock_operations_authority()
        fulfillment_model = self.env['csa.stock.fulfillment']
        batch_model = self.env['csa.drop.site.batch']
        entitlement_model = self.env['csa.entitlement']
        for distribution in self:
            pending_entitlements = entitlement_model.search_count([
                ('distribution_id', '=', distribution.id),
                ('state', 'not in', ['delivered', 'cancelled', 'skipped', 'donation_intent']),
            ])
            invalid_non_stock_fulfillments = fulfillment_model.search_count([
                ('allocation_id.distribution_id', '=', distribution.id),
                ('entitlement_id.state', 'in', ['skipped', 'donation_intent']),
            ])
            unreconciled_fulfillments = fulfillment_model.search_count([
                ('allocation_id.distribution_id', '=', distribution.id),
                ('custody_state', 'not in', ['member_handed_off', 'cancelled']),
            ])
            batches = batch_model.search([('allocation_id.distribution_id', '=', distribution.id)])
            if (
                pending_entitlements
                or invalid_non_stock_fulfillments
                or unreconciled_fulfillments
                or not batches
                or any(batch.reconciliation_state != 'reconciled' for batch in batches)
            ):
                raise ValidationError(_('Every fulfillment must be reconciled before distribution completion.'))
        return super().action_complete()


class CsaEntitlement(models.Model):
    _inherit = "csa.entitlement"

    def action_mark_delivered(self):
        raise AccessError(_("Entitlements are delivered only by the authorized stock handoff action."))

    def _mark_delivered_from_stock_handoff(self, fulfillment):
        self.ensure_one()
        if (
            fulfillment.entitlement_id != self
            or fulfillment.company_id != self.company_id
            or fulfillment.picking_id.state != "done"
            or self.state not in {"scheduled", "ready"}
        ):
            raise ValidationError(_("The native handoff does not match an active entitlement."))
        return self._write_authorized({"state": "delivered"})


class CsaStockFulfillment(models.Model):
    _name = "csa.stock.fulfillment"
    _description = "CSA Entitlement Stock Fulfillment"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True)
    entitlement_id = fields.Many2one("csa.entitlement", required=True, ondelete="restrict", check_company=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    picking_id = fields.Many2one("stock.picking", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    reservation_state = fields.Selection([
        ("not_attempted", "Not Attempted"),
        ("zero", "Zero Reserved"),
        ("partial", "Partially Reserved"),
        ("full", "Fully Reserved"),
    ], required=True, default="not_attempted", readonly=True, index=True)
    custody_state = fields.Selection([
        ("generated", "Generated"),
        ("reservation_blocked", "Reservation Blocked"),
        ("ready_for_pack", "Ready for Pack"),
        ("packed", "Packed"),
        ("dispatched", "Dispatched"),
        ("site_received", "Site Received"),
        ("member_handed_off", "Member Handed Off"),
        ("cancelled", "Cancelled"),
        ("needs_reconciliation", "Needs Reconciliation"),
    ], required=True, default="generated", readonly=True, index=True)
    reservation_ids = fields.One2many("csa.stock.reservation", "fulfillment_id", readonly=True)
    _entitlement_uniq = models.Constraint(
        "UNIQUE(entitlement_id)", "An entitlement can have only one stock fulfillment."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA stock fulfillment is generated from an approved allocation."))

    def write(self, values):
        raise AccessError(_("CSA stock fulfillment state is managed by authorized operations."))

    def unlink(self):
        raise AccessError(_("CSA stock fulfillment records are retained as operational evidence."))

    @api.model
    def _create_from_stock_generation(self, values):
        self._validate_generation_values(values)
        return super(CsaStockFulfillment, self).create([values])

    @api.model
    def _validate_generation_values(self, values):
        allocation = self.env["csa.allocation"].browse(values.get("allocation_id")).exists()
        entitlement = self.env["csa.entitlement"].browse(values.get("entitlement_id")).exists()
        drop_site = self.env["csa.drop.site"].browse(values.get("drop_site_id")).exists()
        picking = self.env["stock.picking"].browse(values.get("picking_id")).exists()
        if not all([allocation, entitlement, drop_site, picking]):
            raise ValidationError(_("Stock fulfillment generation requires complete existing records."))
        links_match = [
            allocation.state == "approved",
            allocation.distribution_id == entitlement.distribution_id,
            entitlement.effective_drop_site_id == drop_site,
            allocation.company_id == entitlement.company_id,
            picking.company_id == allocation.company_id,
            picking.partner_id == entitlement.membership_id.partner_id,
        ]
        if not all(links_match):
            raise ValidationError(_("Stock fulfillment links must match the approved entitlement."))

    def _write_from_stock_operation(self, values):
        return super(CsaStockFulfillment, self.sudo()).write(values)

    def _require_operations_authority(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can operate stock fulfillment."))
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("CSA stock operations require native Inventory User authority."))

    def _normalize_legacy_demand_only(self):
        """Convert only demonstrably draft Cycle 1 move lines to demand-only moves."""
        reservation_model = self.env["csa.stock.reservation"]
        for fulfillment in self.filtered(lambda item: not item.reservation_ids):
            if fulfillment.custody_state != "generated":
                raise ValidationError(_("A legacy fulfillment has an unsafe custody state."))
            for move in fulfillment.picking_id.move_ids:
                allocation_line = fulfillment._legacy_allocation_line_for_move(move)
                if move.state not in {"draft", "confirmed", "assigned"} or move.picked:
                    raise ValidationError(_("A legacy fulfillment has processed native demand."))
                if not fulfillment._is_safe_legacy_move_line(move, allocation_line):
                    raise ValidationError(_("A legacy fulfillment cannot be normalized safely."))
                move.move_line_ids.unlink()
                move.invalidate_recordset(["move_line_ids", "quantity", "state"])
                reservation_model._create_from_stock_generation({
                    "fulfillment_id": fulfillment.id,
                    "allocation_line_id": allocation_line.id,
                    "move_id": move.id,
                })
        return True

    def _legacy_allocation_line_for_move(self, move):
        self.ensure_one()
        lines = self.allocation_id.line_ids.filtered(
            lambda line: line.share_plan_id == self.entitlement_id.membership_id.share_plan_id
            and line.product_id == move.product_id
            and line.product_id.uom_id == move.product_uom
        )
        if len(lines) != 1:
            raise ValidationError(_("A legacy move does not map to one approved allocation line."))
        return lines

    def _is_safe_legacy_move_line(self, move, allocation_line):
        self.ensure_one()
        move_lines = move.move_line_ids
        selected_lot = allocation_line.availability_line_id.lot_id
        observed_quantity = sum(move_lines.mapped("quantity"))
        checks = [
            float_compare(
                observed_quantity, move.product_uom_qty,
                precision_rounding=move.product_uom.rounding,
            ) == 0,
            move_lines.product_id == move.product_id,
            move_lines.product_uom_id == move.product_uom,
            move_lines.lot_id == selected_lot,
            not move_lines.picked,
            not move_lines.result_package_id,
            not move_lines.owner_id,
            not self._legacy_move_has_native_reservation(move, selected_lot),
        ]
        return bool(move_lines) and all(checks)

    def _legacy_move_has_native_reservation(self, move, selected_lot):
        self.ensure_one()
        quants = self.env["stock.quant"].search([
            ("product_id", "=", move.product_id.id),
            ("location_id", "=", move.location_id.id),
            ("lot_id", "=", selected_lot.id),
            ("reserved_quantity", ">", 0),
        ])
        return not float_is_zero(
            sum(quants.mapped("reserved_quantity")),
            precision_rounding=move.product_id.uom_id.rounding,
        )

    def _observe_native_reservation(self):
        shortage_model = self.env["csa.stock.shortage"]
        for fulfillment in self:
            states = []
            for reservation in fulfillment.reservation_ids:
                reservation._validate_native_link()
                required = reservation.move_id.product_uom_qty
                reserved = reservation._native_reserved_quantity()
                state = reservation._reservation_state(required, reserved)
                shortage = max(required - reserved, 0.0)
                reservation._write_from_stock_operation({
                    "required_quantity": required,
                    "reserved_quantity": reserved,
                    "short_quantity": shortage,
                    "state": state,
                })
                shortage_model._upsert_from_reservation(reservation, shortage)
                states.append(state)
            summary = self._reservation_summary(states)
            custody_state = fulfillment._custody_state_for_reservation(summary)
            fulfillment._write_from_stock_operation({
                "reservation_state": summary,
                "custody_state": custody_state,
            })
        return True

    def _reservation_summary(self, states):
        if not states:
            return "not_attempted"
        if "zero" in states:
            return "zero"
        if "partial" in states:
            return "partial"
        return "full"

    def _custody_state_for_reservation(self, summary):
        if self.custody_state not in {"generated", "reservation_blocked", "ready_for_pack"}:
            return self.custody_state
        return "ready_for_pack" if summary == "full" else "reservation_blocked"

    def action_retry_reservation(self):
        self._require_operations_authority()
        allocations = self.mapped("allocation_id")
        for allocation in allocations:
            if allocation.state != "fulfilled":
                raise ValidationError(_("Only generated allocations can retry reservation."))
            allocation._assign_and_observe_stock_reservations()
        return True

    def _batch_for_custody(self):
        self.ensure_one()
        batch = self.env["csa.drop.site.batch"].search([
            ("allocation_id", "=", self.allocation_id.id),
            ("drop_site_id", "=", self.drop_site_id.id),
        ], limit=1)
        if not batch:
            raise ValidationError(_("A stock fulfillment requires its generated drop-site batch."))
        return batch

    def _record_custody_transition(self, event_type, expected_state, next_state):
        self._require_operations_authority()
        event_model = self.env["csa.stock.custody.event"]
        for fulfillment in self:
            if fulfillment.custody_state == next_state:
                if not event_model.search([("operation_key", "=", fulfillment._operation_key(event_type))], limit=1):
                    raise ValidationError(_("Custody state is missing its immutable evidence."))
                continue
            if fulfillment.custody_state != expected_state:
                raise ValidationError(_("The fulfillment is not in the required custody state."))
            if next_state != "cancelled" and fulfillment.picking_id.state in {"cancel", "done"}:
                raise ValidationError(_("The native picking is no longer eligible for this custody step."))
            # Re-observe native reservation before recording evidence: the
            # stored projection may be stale, and immutable custody events must
            # attest the live native state, not a remembered one.
            fulfillment._observe_native_reservation()
            if next_state == "packed" and fulfillment.reservation_state != "full":
                raise ValidationError(_("Only fully reserved fulfillment can be packed."))
            event_model._create_from_custody_transition(fulfillment, event_type, next_state)
            fulfillment._write_from_stock_operation({"custody_state": next_state})
        return True

    def _operation_key(self, event_type):
        self.ensure_one()
        return f"{event_type}:{self.id}:{self._batch_for_custody().manifest_revision}"

    def action_record_packed(self):
        return self._record_custody_transition("packed", "ready_for_pack", "packed")

    def action_record_dispatched(self):
        result = self._record_custody_transition("dispatched", "packed", "dispatched")
        for fulfillment in self:
            distribution = fulfillment.allocation_id.distribution_id
            if distribution.state == "operations_frozen":
                distribution.action_start()
        return result

    def action_record_site_received(self):
        return self._record_custody_transition("site_received", "dispatched", "site_received")

    def _record_reconciliation_outcome(self, event_type, next_state):
        event_model = self.env["csa.stock.custody.event"]
        if self.custody_state == next_state:
            existing = event_model.search([
                ("operation_key", "=", self._operation_key(event_type)),
            ], limit=1)
            if not existing:
                raise ValidationError(_("A terminal stock outcome is missing immutable evidence."))
            return existing
        event = event_model._create_from_custody_transition(self, event_type, next_state)
        self._write_from_stock_operation({"custody_state": next_state})
        return event

    _PRE_DISPATCH_CUSTODY_STATES = frozenset({
        "generated", "reservation_blocked", "ready_for_pack", "packed",
    })
    _OPEN_CUSTODY_STATES = frozenset({
        "generated", "reservation_blocked", "ready_for_pack", "packed",
        "dispatched", "site_received",
    })

    def action_reconcile_native_outcome(self):
        self._require_operations_authority()
        for fulfillment in self:
            if fulfillment.custody_state in {"member_handed_off", "cancelled"}:
                continue
            picking = fulfillment.picking_id
            if picking.state == "cancel":
                # Stock that already left custody cannot be terminally cancelled
                # from a native cancellation: that would reconcile a fulfillment
                # whose goods were dispatched or received at a site. Only a
                # pre-dispatch cancellation may close the CSA pair terminally.
                if (
                    fulfillment.custody_state not in self._PRE_DISPATCH_CUSTODY_STATES
                    or fulfillment.entitlement_id.state not in {"scheduled", "ready"}
                ):
                    fulfillment._record_reconciliation_outcome("native_cancelled", "needs_reconciliation")
                else:
                    fulfillment.entitlement_id._cancel_for_authorized_distribution()
                    fulfillment._record_reconciliation_outcome("native_cancelled", "cancelled")
            elif picking.state == "done":
                event_type = "native_backorder" if picking.backorder_ids else "native_done"
                fulfillment._record_reconciliation_outcome(event_type, "needs_reconciliation")
            else:
                fulfillment._observe_native_reservation()
        return True

    def action_record_member_handoff(self):
        self._require_operations_authority()
        event_model = self.env["csa.stock.custody.event"]
        for fulfillment in self:
            if fulfillment.custody_state == "member_handed_off":
                if not event_model.search([
                    ("operation_key", "=", fulfillment._operation_key("member_handed_off")),
                ], limit=1):
                    raise ValidationError(_("A delivered fulfillment is missing immutable handoff evidence."))
                continue
            if fulfillment.custody_state != "site_received":
                raise ValidationError(_("Only a site-received fulfillment can be handed off."))
            # Re-observe native reservation and links: the stored projection may
            # be stale and must not authorize an irreversible handoff.
            fulfillment._observe_native_reservation()
            if fulfillment.reservation_state != "full":
                raise ValidationError(_("Only a fully reserved site-received fulfillment can be handed off."))
            picking = fulfillment.picking_id
            if picking.state in {"cancel", "done"}:
                raise ValidationError(_("The native picking is not eligible for member handoff."))
            result = picking.button_validate()
            if result is not True:
                raise ValidationError(_("Native picking validation requires an unsupported interactive step."))
            picking.invalidate_recordset(["state", "backorder_ids"])
            if picking.state != "done" or picking.backorder_ids:
                raise ValidationError(_("Native picking handoff did not complete without a backorder."))
            fulfillment.entitlement_id._mark_delivered_from_stock_handoff(fulfillment)
            fulfillment._record_reconciliation_outcome("member_handed_off", "member_handed_off")
        return True

    def _is_reconciled(self):
        self.ensure_one()
        has_open_shortage = any(shortage.state == "awaiting_stock" for shortage in self.env[
            "csa.stock.shortage"
        ].search([("fulfillment_id", "=", self.id)]))
        if self.custody_state == "member_handed_off":
            return (
                self.entitlement_id.state == "delivered"
                and self.picking_id.state == "done"
                and not has_open_shortage
            )
        return (
            self.custody_state == "cancelled"
            and self.entitlement_id.state == "cancelled"
            and self.picking_id.state == "cancel"
        )

    def action_cancel_pre_dispatch(self):
        self._require_operations_authority()
        event_model = self.env["csa.stock.custody.event"]
        cancellable_states = {"generated", "reservation_blocked", "ready_for_pack", "packed"}
        for fulfillment in self:
            if fulfillment.custody_state == "cancelled":
                continue
            if (
                fulfillment.custody_state not in cancellable_states
                or fulfillment.picking_id.state in {"cancel", "done"}
            ):
                raise ValidationError(_("Only pre-dispatch, not-done fulfillment can be cancelled."))
            if fulfillment.entitlement_id.state not in {"scheduled", "ready"}:
                raise ValidationError(_("Only active entitlement fulfillment can be cancelled."))
            fulfillment.picking_id.action_cancel()
            fulfillment.entitlement_id._cancel_for_authorized_distribution()
            event_model._create_from_custody_transition(fulfillment, "cancelled", "cancelled")
            fulfillment._write_from_stock_operation({"custody_state": "cancelled"})
        return True

    @api.model
    def _recallable_partners_for_lot(self, lot):
        if isinstance(lot, int):
            lot = self.env["stock.lot"].browse(lot)
        reservations = self.env["csa.stock.reservation"].search([
            ("allocation_line_id.availability_line_id.lot_id", "=", lot.id),
        ])
        return reservations.mapped("fulfillment_id.entitlement_id.membership_id.partner_id")


class CsaStockReservation(models.Model):
    _name = "csa.stock.reservation"
    _description = "CSA Stock Reservation Observation"
    _check_company_auto = True

    fulfillment_id = fields.Many2one("csa.stock.fulfillment", required=True, ondelete="restrict", check_company=True)
    allocation_line_id = fields.Many2one("csa.allocation.line", required=True, ondelete="restrict", check_company=True)
    move_id = fields.Many2one("stock.move", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="fulfillment_id.company_id", store=True, index=True)
    product_id = fields.Many2one(related="move_id.product_id", store=True, readonly=True)
    product_uom_id = fields.Many2one(related="move_id.product_uom", store=True, readonly=True)
    required_quantity = fields.Float(readonly=True)
    reserved_quantity = fields.Float(readonly=True)
    short_quantity = fields.Float(readonly=True)
    state = fields.Selection([
        ("zero", "Zero Reserved"),
        ("partial", "Partially Reserved"),
        ("full", "Fully Reserved"),
    ], readonly=True, index=True)
    _fulfillment_line_uniq = models.Constraint(
        "UNIQUE(fulfillment_id, allocation_line_id)",
        "A fulfillment has one reservation observation per allocation line."
    )
    _move_uniq = models.Constraint("UNIQUE(move_id)", "A stock move has one CSA reservation observation.")

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA reservation observations are generated from native stock demand."))

    def write(self, values):
        raise AccessError(_("CSA reservation observations are updated only after native assignment."))

    def unlink(self):
        raise AccessError(_("CSA reservation observations are retained for stock reconciliation."))

    @api.model
    def _create_from_stock_generation(self, values):
        self._validate_generation_values(values)
        return super(CsaStockReservation, self.sudo()).create([values])

    @api.model
    def _validate_generation_values(self, values):
        fulfillment = self.env["csa.stock.fulfillment"].browse(values.get("fulfillment_id")).exists()
        allocation_line = self.env["csa.allocation.line"].browse(values.get("allocation_line_id")).exists()
        move = self.env["stock.move"].browse(values.get("move_id")).exists()
        if not all([fulfillment, allocation_line, move]):
            raise ValidationError(_("Reservation generation requires complete existing records."))
        links_match = [
            allocation_line.allocation_id == fulfillment.allocation_id,
            allocation_line.share_plan_id == fulfillment.entitlement_id.membership_id.share_plan_id,
            move.picking_id == fulfillment.picking_id,
            move.product_id == allocation_line.product_id,
            move.product_uom == allocation_line.product_id.uom_id,
            move.company_id == fulfillment.company_id,
        ]
        if not all(links_match):
            raise ValidationError(_("Reservation demand must match its approved fulfillment."))

    def _write_from_stock_operation(self, values):
        return super(CsaStockReservation, self.sudo()).write(values)

    def _reservation_state(self, required, reserved):
        self.ensure_one()
        rounding = self.product_uom_id.rounding
        if float_is_zero(reserved, precision_rounding=rounding):
            return "zero"
        if float_compare(reserved, required, precision_rounding=rounding) >= 0:
            return "full"
        return "partial"

    def _native_reserved_quantity(self):
        self.ensure_one()
        move_lines = self.env["stock.move.line"].search([("move_id", "=", self.move_id.id)])
        return sum(
            line.product_uom_id._compute_quantity(
                line.quantity, self.move_id.product_uom, round=False
            )
            for line in move_lines
        )

    def _validate_native_link(self):
        self.ensure_one()
        self._validate_generation_values({
            "fulfillment_id": self.fulfillment_id.id,
            "allocation_line_id": self.allocation_line_id.id,
            "move_id": self.move_id.id,
        })
        selected_lot = self.allocation_line_id.availability_line_id.lot_id
        reserved_lots = self.move_id.move_line_ids.filtered(
            lambda line: not float_is_zero(
                line.quantity, precision_rounding=line.product_uom_id.rounding
            )
        ).lot_id
        if self.product_id.tracking != "none" and reserved_lots and reserved_lots - selected_lot:
            raise ValidationError(_("Native reservation selected a lot outside the approved allocation."))


class CsaStockShortage(models.Model):
    _name = "csa.stock.shortage"
    _description = "CSA Stock Shortage"
    _check_company_auto = True

    fulfillment_id = fields.Many2one("csa.stock.fulfillment", required=True, ondelete="restrict", check_company=True)
    allocation_line_id = fields.Many2one("csa.allocation.line", required=True, ondelete="restrict", check_company=True)
    reservation_id = fields.Many2one("csa.stock.reservation", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="fulfillment_id.company_id", store=True, index=True)
    product_id = fields.Many2one(related="reservation_id.product_id", store=True, readonly=True)
    product_uom_id = fields.Many2one(related="reservation_id.product_uom_id", store=True, readonly=True)
    quantity = fields.Float(readonly=True)
    state = fields.Selection([
        ("awaiting_stock", "Awaiting Stock"),
        ("resolved", "Resolved"),
    ], required=True, readonly=True, index=True)
    _fulfillment_line_uniq = models.Constraint(
        "UNIQUE(fulfillment_id, allocation_line_id)",
        "A fulfillment has one current shortage per allocation line."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA shortages are observed from native stock assignment."))

    def write(self, values):
        raise AccessError(_("CSA shortages are updated only after native assignment."))

    def unlink(self):
        raise AccessError(_("CSA shortages are retained as operational evidence."))

    @api.model
    def _upsert_from_reservation(self, reservation, quantity):
        values = {
            "fulfillment_id": reservation.fulfillment_id.id,
            "allocation_line_id": reservation.allocation_line_id.id,
            "reservation_id": reservation.id,
            "quantity": quantity,
            "state": "resolved" if float_is_zero(
                quantity, precision_rounding=reservation.product_uom_id.rounding
            ) else "awaiting_stock",
        }
        shortage = self.sudo().search([
            ("fulfillment_id", "=", reservation.fulfillment_id.id),
            ("allocation_line_id", "=", reservation.allocation_line_id.id),
        ], limit=1)
        if shortage:
            return super(CsaStockShortage, shortage).write(values)
        return super(CsaStockShortage, self.sudo()).create([values])


class CsaStockCustodyEvent(models.Model):
    _name = "csa.stock.custody.event"
    _description = "CSA Stock Custody Event"
    _order = "recorded_at, id"
    _check_company_auto = True

    fulfillment_id = fields.Many2one("csa.stock.fulfillment", required=True, ondelete="restrict", check_company=True)
    allocation_id = fields.Many2one(related="fulfillment_id.allocation_id", store=True, readonly=True)
    entitlement_id = fields.Many2one(related="fulfillment_id.entitlement_id", store=True, readonly=True)
    drop_site_id = fields.Many2one(related="fulfillment_id.drop_site_id", store=True, readonly=True)
    batch_id = fields.Many2one("csa.drop.site.batch", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="fulfillment_id.company_id", store=True, index=True)
    event_type = fields.Selection([
        ("packed", "Packed"),
        ("dispatched", "Dispatched"),
        ("site_received", "Site Received"),
        ("member_handed_off", "Member Handed Off"),
        ("cancelled", "Cancelled"),
        ("native_cancelled", "Native Cancellation Reconciled"),
        ("native_done", "Native Completion Requires Reconciliation"),
        ("native_backorder", "Native Backorder Requires Reconciliation"),
        ("reconciled", "Reconciled"),
    ], required=True, readonly=True, index=True)
    custody_state = fields.Selection(related="fulfillment_id.custody_state", readonly=True)
    manifest_revision = fields.Integer(required=True, readonly=True)
    operation_key = fields.Char(required=True, readonly=True, index=True)
    recorded_by_id = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict")
    recorded_at = fields.Datetime(required=True, readonly=True)
    _operation_key_uniq = models.Constraint(
        "UNIQUE(operation_key)", "A custody operation can be recorded only once."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA custody events are append-only authorized operations."))

    def write(self, values):
        raise AccessError(_("CSA custody events are immutable."))

    def unlink(self):
        raise AccessError(_("CSA custody events are immutable."))

    @api.model
    def _create_authorized_evidence(self, values):
        # Private creation seam; public create() stays denied.
        elevated = self.sudo()
        return super(CsaStockCustodyEvent, elevated).create([values])

    def _write_authorized_evidence(self, values):
        # Private link seam used only while recording a linked correction.
        elevated = self.sudo()
        return super(CsaStockCustodyEvent, elevated).write(values)

    @api.model
    def _create_from_custody_transition(self, fulfillment, event_type, next_state):
        batch = fulfillment._batch_for_custody()
        operation_key = fulfillment._operation_key(event_type)
        existing = self.sudo().search([('operation_key', '=', operation_key)], limit=1)
        if existing:
            if existing.fulfillment_id != fulfillment or existing.event_type != event_type:
                raise ValidationError(_('Custody operation key conflicts with existing evidence.'))
            return existing
        return self._create_authorized_evidence({
            'fulfillment_id': fulfillment.id,
            'batch_id': batch.id,
            'event_type': event_type,
            'manifest_revision': batch.manifest_revision,
            'operation_key': operation_key,
            'recorded_by_id': self.env.user.id,
            'recorded_at': fields.Datetime.now(),
        })


class CsaDropSiteBatch(models.Model):
    _name = "csa.drop.site.batch"
    _description = "CSA Drop-site Batch"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    batch_id = fields.Many2one("stock.picking.batch", required=True, ondelete="restrict", check_company=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    manifest_revision = fields.Integer(required=True, readonly=True, default=1)
    reconciliation_state = fields.Selection([("open", "Open"), ("reconciled", "Reconciled")], required=True, readonly=True, default="open", index=True)
    _allocation_site_uniq = models.Constraint(
        "UNIQUE(allocation_id, drop_site_id)", "A site has one batch per allocation."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("CSA drop-site batches are generated from an approved allocation."))

    def write(self, values):
        raise AccessError(_("CSA drop-site batch identity is immutable after generation."))

    def unlink(self):
        raise AccessError(_("CSA drop-site batches are retained as operational evidence."))

    def _write_from_stock_operation(self, values):
        return super(CsaDropSiteBatch, self.sudo()).write(values)

    @api.model
    def _create_from_stock_generation(self, values):
        return super(CsaDropSiteBatch, self).create([values])

    def action_reconcile(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can reconcile a drop-site batch."))
        if not self.env.user.has_group("stock.group_stock_user"):
            raise AccessError(_("CSA stock reconciliation requires native Inventory User authority."))
        event_model = self.env["csa.stock.custody.event"]
        for batch in self:
            fulfillments = self.env["csa.stock.fulfillment"].search([
                ("allocation_id", "=", batch.allocation_id.id),
                ("drop_site_id", "=", batch.drop_site_id.id),
            ])
            if not fulfillments or any(not fulfillment._is_reconciled() for fulfillment in fulfillments):
                raise ValidationError(_("Every site fulfillment must have a reconciled terminal outcome."))
            for fulfillment in fulfillments:
                event_model._create_from_custody_transition(
                    fulfillment, "reconciled", fulfillment.custody_state
                )
            if batch.reconciliation_state != "reconciled":
                batch._write_from_stock_operation({"reconciliation_state": "reconciled"})
        return True


class CsaDispatchRosterLine(models.Model):
    _name = "csa.dispatch.roster.line"
    _description = "CSA Dispatch Roster Line"
    _check_company_auto = True

    allocation_id = fields.Many2one("csa.allocation", required=True, ondelete="restrict", check_company=True, groups="csa_core.group_csa_manager")
    entitlement_id = fields.Many2one("csa.entitlement", required=True, ondelete="restrict", check_company=True, groups="csa_core.group_csa_manager")
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    distribution_date = fields.Date(related="allocation_id.distribution_date", store=True)
    member_name = fields.Char(required=True)
    picking_name = fields.Char(required=True)
    company_id = fields.Many2one(related="allocation_id.company_id", store=True, index=True)
    _entitlement_uniq = models.Constraint(
        "UNIQUE(entitlement_id)", "An entitlement has one dispatch roster line."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("Dispatch rosters are generated from stock fulfillment."))

    def write(self, values):
        raise AccessError(_("Dispatch roster rows are frozen generated data."))

    def unlink(self):
        raise AccessError(_("Dispatch roster rows are retained as operational evidence."))

    @api.model
    def _create_from_stock_generation_for_allocation(self, allocation):
        for fulfillment in self.env["csa.stock.fulfillment"].search([
            ("allocation_id", "=", allocation.id),
        ]):
            if not self.search([("entitlement_id", "=", fulfillment.entitlement_id.id)], limit=1):
                super(CsaDispatchRosterLine, self).create([{
                    "allocation_id": allocation.id,
                    "entitlement_id": fulfillment.entitlement_id.id,
                    "drop_site_id": fulfillment.drop_site_id.id,
                    "member_name": fulfillment.entitlement_id.membership_id.partner_id.name,
                    "picking_name": fulfillment.picking_id.name,
                }])
