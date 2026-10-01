import hashlib
import json

from odoo import _, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain


class CsaEntitlement(models.Model):
    _inherit = "csa.entitlement"

    stock_fulfillment_ids = fields.One2many("csa.stock.fulfillment", "entitlement_id")

    def _member_portal_upcoming_domain(self):
        return super()._member_portal_upcoming_domain() & ~Domain(
            "stock_fulfillment_ids", "any", Domain("custody_state", "=", "missed"))

    def _has_stock_fulfillment(self):
        self.ensure_one()
        return bool(self.env["csa.stock.fulfillment"].search_count([
            ("entitlement_id", "=", self.id),
        ]))

    def _member_portal_outcome_label(self):
        """Optional native-custody observation, without exposing stock records."""
        self.ensure_one()
        if self.env["csa.stock.fulfillment"].search_count([
            ("entitlement_id", "=", self.id), ("company_id", "=", self.company_id.id),
            ("custody_state", "=", "missed"),
        ], limit=1):
            return "Missed pickup"
        return super()._member_portal_outcome_label()


class CsaStockFulfillment(models.Model):
    _inherit = "csa.stock.fulfillment"

    custody_state = fields.Selection(
        selection_add=[("missed", "Missed Pickup")],
        ondelete={"missed": "set default"},
    )

    _MISSED_CORRECTION_REASONS = frozenset({
        "member_present", "wrong_member", "operator_error", "other",
    })

    def _outcome_payload_hash(self, operation, predecessor, result, reason_code, note, original_event=False):
        self.ensure_one()
        batch = self._batch_for_custody()
        payload = {
            "operation": operation,
            "target": [self._name, self.id],
            "predecessor": predecessor,
            "result": result,
            "reason_code": reason_code,
            "reason_note": note,
            "manifest_revision": batch.manifest_revision,
            "original_event": original_event.id if original_event else False,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    def _require_open_missed_preconditions(self, expected_custody):
        self.ensure_one()
        if self.custody_state != expected_custody:
            raise ValidationError(_("The fulfillment is not in the required custody state."))
        if self.allocation_id.distribution_id.state != "in_progress":
            raise ValidationError(_("Missed-pickup evidence requires an in-progress distribution."))
        if self.entitlement_id.state not in {"scheduled", "ready"}:
            raise ValidationError(_("Missed-pickup evidence requires an active entitlement."))
        if self.picking_id.state in {"cancel", "done"}:
            raise ValidationError(_("The native picking is no longer eligible for this operation."))
        self._observe_native_reservation()
        if self.reservation_state != "full":
            raise ValidationError(_("Missed-pickup evidence requires a fully reserved fulfillment."))

    def _find_outcome_event(self, operation_key, payload_hash):
        event = self.env["csa.stock.custody.event"].sudo().search([
            ("operation_key", "=", operation_key),
        ], limit=1)
        if event and event.payload_hash != payload_hash:
            raise ValidationError(_("This custody operation was already recorded with different evidence."))
        return event

    def _open_outcome_wizard(self, operation):
        self.ensure_one()
        self._require_operations_authority()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'csa.fulfillment.outcome.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_fulfillment_id': self.id,
                'default_operation': operation,
            },
        }

    def action_open_missed_wizard(self):
        return self._open_outcome_wizard('missed')

    def action_open_correct_missed_wizard(self):
        return self._open_outcome_wizard('correct_missed')

    def action_record_missed(self):
        self.ensure_one()
        self._require_operations_authority()
        operation_key = self._operation_key("missed_observed")
        payload_hash = self._outcome_payload_hash(
            "missed_observed", "site_received", "missed", "pickup_window_closed", ""
        )
        event = self._find_outcome_event(operation_key, payload_hash)
        if event:
            if self.custody_state != "missed" or event.fulfillment_id != self:
                raise ValidationError(_("Missed-pickup evidence does not match the current projection."))
            return event
        self._require_open_missed_preconditions("site_received")
        event = self.env["csa.stock.custody.event"]._create_outcome_event({
            "fulfillment_id": self.id,
            "event_type": "missed_observed",
            "resulting_custody_state": "missed",
            "reason_code": "pickup_window_closed",
            "reason_note": False,
            "operation_key": operation_key,
            "payload_hash": payload_hash,
        })
        self._write_from_stock_operation({"custody_state": "missed"})
        return event

    def action_correct_missed(self, reason_code, note=False):
        self.ensure_one()
        self._require_operations_authority()
        note = (note or "").strip()
        if reason_code not in self._MISSED_CORRECTION_REASONS:
            raise ValidationError(_("This correction requires an approved reason code."))
        if reason_code == "other" and not note:
            raise ValidationError(_("The other reason code requires a note."))
        if len(note) > 500:
            raise ValidationError(_("Operational reason notes are limited to 500 characters."))
        event_model = self.env["csa.stock.custody.event"].sudo()
        missed_event = event_model.search([
            ("fulfillment_id", "=", self.id),
            ("event_type", "=", "missed_observed"),
            ("reversed_by_id", "=", False),
        ], order="id desc", limit=1)
        if not missed_event:
            prior_correction = event_model.search([
                ("fulfillment_id", "=", self.id),
                ("event_type", "=", "missed_corrected"),
            ], order="id desc", limit=1)
            if not prior_correction:
                raise ValidationError(_("The missed-pickup observation is unavailable for correction."))
            missed_event = prior_correction.reverses_event_id
            operation_key = f"custody-event:{missed_event.id}:correction"
            payload_hash = self._outcome_payload_hash(
                "missed_corrected", "missed", "site_received", reason_code, note, missed_event
            )
            event = self._find_outcome_event(operation_key, payload_hash)
            if event and event.fulfillment_id == self and self.custody_state == "site_received":
                return event
            raise ValidationError(_("Correction evidence does not match the current projection."))
        operation_key = f"custody-event:{missed_event.id}:correction"
        payload_hash = self._outcome_payload_hash(
            "missed_corrected", "missed", "site_received", reason_code, note, missed_event
        )
        event = self._find_outcome_event(operation_key, payload_hash)
        if event:
            if self.custody_state != "site_received":
                raise ValidationError(_("Correction evidence does not match the current projection."))
            return event
        self._require_open_missed_preconditions("missed")
        event = self.env["csa.stock.custody.event"]._create_outcome_event({
            "fulfillment_id": self.id,
            "event_type": "missed_corrected",
            "resulting_custody_state": "site_received",
            "reason_code": reason_code,
            "reason_note": note,
            "operation_key": operation_key,
            "payload_hash": payload_hash,
            "reverses_event_id": missed_event.id,
        })
        self._write_from_stock_operation({"custody_state": "site_received"})
        return event


class CsaStockCustodyEvent(models.Model):
    _inherit = "csa.stock.custody.event"

    event_type = fields.Selection(
        selection_add=[
            ("missed_observed", "Missed Pickup Observed"),
            ("missed_corrected", "Missed Pickup Corrected"),
        ],
        ondelete={"missed_observed": "cascade", "missed_corrected": "cascade"},
    )
    reason_code = fields.Char(readonly=True)
    reason_note = fields.Char(readonly=True)
    resulting_custody_state = fields.Selection([
        ("site_received", "Site Received"),
        ("missed", "Missed Pickup"),
    ], readonly=True)
    payload_hash = fields.Char(readonly=True)
    reverses_event_id = fields.Many2one("csa.stock.custody.event", readonly=True, ondelete="restrict")
    reversed_by_id = fields.Many2one("csa.stock.custody.event", readonly=True, ondelete="restrict")

    def _create_outcome_event(self, values):
        fulfillment = self.env["csa.stock.fulfillment"].browse(values.get("fulfillment_id")).exists()
        if not fulfillment or fulfillment.company_id != self.env.company:
            raise ValidationError(_("Custody evidence requires an accessible fulfillment."))
        batch = fulfillment._batch_for_custody()
        reverse = self.browse(values.get("reverses_event_id")).exists()
        if reverse and (reverse.fulfillment_id != fulfillment or reverse.reversed_by_id):
            raise ValidationError(_("Custody evidence can be corrected only once."))
        existing = self.sudo().search([("operation_key", "=", values["operation_key"])], limit=1)
        if existing:
            if existing.payload_hash != values["payload_hash"]:
                raise ValidationError(_("Custody evidence conflicts with the prior retry."))
            return existing
        values.update({
            "batch_id": batch.id,
            "manifest_revision": batch.manifest_revision,
            "recorded_by_id": self.env.user.id,
            "recorded_at": fields.Datetime.now(),
        })
        event = self._create_authorized_evidence(values)
        if reverse:
            reverse._write_authorized_evidence({'reversed_by_id': event.id})
        return event


class CsaDropSiteBatch(models.Model):
    _inherit = "csa.drop.site.batch"

    fulfillment_count = fields.Integer(compute="_compute_operator_summary")
    full_reservation_count = fields.Integer(compute="_compute_operator_summary")
    partial_reservation_count = fields.Integer(compute="_compute_operator_summary")
    zero_reservation_count = fields.Integer(compute="_compute_operator_summary")
    open_shortage_count = fields.Integer(compute="_compute_operator_summary")
    packed_count = fields.Integer(compute="_compute_operator_summary")
    dispatched_count = fields.Integer(compute="_compute_operator_summary")
    site_received_count = fields.Integer(compute="_compute_operator_summary")
    member_handed_off_count = fields.Integer(compute="_compute_operator_summary")
    missed_count = fields.Integer(compute="_compute_operator_summary")
    cancelled_count = fields.Integer(compute="_compute_operator_summary")
    skipped_entitlement_count = fields.Integer(compute="_compute_operator_summary")
    donation_intent_entitlement_count = fields.Integer(compute="_compute_operator_summary")
    reconciliation_needed_count = fields.Integer(compute="_compute_operator_summary")

    def _compute_operator_summary(self):
        fulfillment_model = self.env["csa.stock.fulfillment"]
        shortage_model = self.env["csa.stock.shortage"]
        entitlement_model = self.env["csa.entitlement"]
        for batch in self:
            fulfillments = fulfillment_model.search([
                ("allocation_id", "=", batch.allocation_id.id),
                ("drop_site_id", "=", batch.drop_site_id.id),
            ])
            custody_counts = {state: len(fulfillments.filtered(
                lambda record, state=state: record.custody_state == state
            )) for state in ("packed", "dispatched", "site_received", "member_handed_off", "missed", "cancelled")}
            site_entitlements = entitlement_model.search([
                ("distribution_id", "=", batch.allocation_id.distribution_id.id),
                ("effective_drop_site_id", "=", batch.drop_site_id.id),
            ])
            batch.fulfillment_count = len(fulfillments)
            batch.full_reservation_count = len(fulfillments.filtered(
                lambda record: record.reservation_state == "full"
            ))
            batch.partial_reservation_count = len(fulfillments.filtered(
                lambda record: record.reservation_state == "partial"
            ))
            batch.zero_reservation_count = len(fulfillments.filtered(
                lambda record: record.reservation_state == "zero"
            ))
            batch.open_shortage_count = shortage_model.search_count([
                ("fulfillment_id", "in", fulfillments.ids),
                ("state", "=", "awaiting_stock"),
            ])
            batch.packed_count = custody_counts["packed"]
            batch.dispatched_count = custody_counts["dispatched"]
            batch.site_received_count = custody_counts["site_received"]
            batch.member_handed_off_count = custody_counts["member_handed_off"]
            batch.missed_count = custody_counts["missed"]
            batch.cancelled_count = custody_counts["cancelled"]
            batch.skipped_entitlement_count = len(site_entitlements.filtered(
                lambda record: record.state == "skipped"
            ))
            batch.donation_intent_entitlement_count = len(site_entitlements.filtered(
                lambda record: record.state == "donation_intent"
            ))
            batch.reconciliation_needed_count = len(fulfillments.filtered(
                lambda record: not record._is_reconciled()
            ))

    def action_open_native_batch(self):
        self.ensure_one()
        self._require_manager_authority()
        self.batch_id.check_access_rights("read")
        self.batch_id.check_access_rule("read")
        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.picking.batch",
            "res_id": self.batch_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def _require_manager_authority(self):
        if not self.env.su and not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can access loading batches."))


class CsaDispatchRosterLine(models.Model):
    _inherit = "csa.dispatch.roster.line"

    share_plan_id = fields.Many2one(related="entitlement_id.membership_id.share_plan_id", readonly=True)
    current_outcome = fields.Selection(related="entitlement_id.state", readonly=True)

    def action_record_member_handoff(self):
        self.ensure_one()
        self._require_manager_authority()
        fulfillment = self._fulfillment_for_roster_action()
        return fulfillment.action_record_member_handoff()

    def action_record_missed(self):
        self.ensure_one()
        self._require_manager_authority()
        return self._fulfillment_for_roster_action().action_record_missed()

    def _fulfillment_for_roster_action(self):
        fulfillment = self.env["csa.stock.fulfillment"].search([
            ("allocation_id", "=", self.allocation_id.id),
            ("entitlement_id", "=", self.entitlement_id.id),
            ("drop_site_id", "=", self.drop_site_id.id),
        ])
        if len(fulfillment) != 1:
            raise ValidationError(_("The roster row does not resolve to one current fulfillment."))
        return fulfillment

    def _require_manager_authority(self):
        if not self.env.su and not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can use roster actions."))
