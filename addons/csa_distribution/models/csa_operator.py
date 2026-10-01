import hashlib
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain


class CsaDistribution(models.Model):
    _inherit = "csa.distribution"

    member_locked_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    member_locked_at = fields.Datetime(readonly=True)

    _LOCK_EVIDENCE_FIELDS = frozenset({"member_locked_by_id", "member_locked_at"})

    @api.model
    def _reject_lock_evidence_context_defaults(self):
        protected_defaults = {f"default_{field}" for field in self._LOCK_EVIDENCE_FIELDS}
        if protected_defaults.intersection(self.env.context):
            raise AccessError(_("Member lock evidence requires the authorized lock action."))

    @api.model
    def default_get(self, fields_list):
        self._reject_lock_evidence_context_defaults()
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        self._reject_lock_evidence_context_defaults()
        for values in values_list:
            if self._LOCK_EVIDENCE_FIELDS.intersection(values):
                raise AccessError(_("Member lock evidence requires the authorized lock action."))
        return super().create(values_list)

    def write(self, values):
        if self._LOCK_EVIDENCE_FIELDS.intersection(values):
            raise AccessError(_("Member lock evidence requires the authorized lock action."))
        return super().write(values)

    def _require_manager_authority(self):
        if not self.env.su and not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can transition distributions."))

    def action_open(self):
        self._require_manager_authority()
        return super().action_open()

    def action_lock_members(self):
        self._require_manager_authority()
        result = super().action_lock_members()
        locked_at = fields.Datetime.now()
        for distribution in self:
            distribution._write_authorized({
                "member_locked_by_id": self.env.user.id,
                "member_locked_at": locked_at,
            })
        return result

    def action_freeze_operations(self):
        self._require_manager_authority()
        return super().action_freeze_operations()

    def action_start(self):
        self._require_manager_authority()
        return super().action_start()

    def action_complete(self):
        self._require_manager_authority()
        return super().action_complete()

    def action_cancel(self):
        self._require_manager_authority()
        return super().action_cancel()


class CsaMembership(models.Model):
    _inherit = "csa.membership"

    def action_cancel(self):
        self._require_manager_authority()
        return super().action_cancel()


class CsaEntitlement(models.Model):
    _inherit = "csa.entitlement"

    state = fields.Selection(
        selection_add=[("skipped", "Skipped"), ("donation_intent", "Donation Intent")],
        ondelete={"skipped": "set default", "donation_intent": "set default"},
    )

    _DISPOSITION_REASONS = frozenset({"member_request", "farm_decision", "other"})
    _REVERSAL_REASONS = frozenset({"request_withdrawn", "operator_error", "other"})

    def _require_manager_authority(self):
        if not self.env.su and not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can authorize entitlement dispositions."))

    def _has_stock_fulfillment(self):
        """Return whether this entitlement already has stock execution evidence."""
        return False

    def _member_portal_outcome_label(self):
        """Scalar outcome only; called after exact-owner projection authorization."""
        self.ensure_one()
        labels = {
            "scheduled": "Scheduled", "ready": "Ready", "delivered": "Delivered",
            "missed": "Missed pickup", "cancelled": "Cancelled", "skipped": "Skipped",
            "donation_intent": "Donation intent (not physical donation or delivery)",
        }
        return labels.get(self.state, "Unavailable")

    def _member_portal_upcoming_domain(self):
        """Generated active commitments; optional adapters may exclude outcomes."""
        from datetime import date

        return Domain([
            ("distribution_date", ">=", date.today()), ("membership_id.state", "=", "active"),
            ("distribution_id.state", "not in", ["cancelled", "completed"]),
            ("state", "in", ["scheduled", "ready"]),
        ])

    def _validate_reason(self, reason_code, note, allowed_codes):
        if reason_code not in allowed_codes:
            raise ValidationError(_("This operation requires an approved reason code."))
        note = (note or "").strip()
        if reason_code == "other" and not note:
            raise ValidationError(_("The other reason code requires a note."))
        if len(note) > 500:
            raise ValidationError(_("Operational reason notes are limited to 500 characters."))
        return note

    def _disposition_payload_hash(self, operation, predecessor, result, reason_code, note, original_event=False):
        self.ensure_one()
        payload = {
            "operation": operation,
            "target": [self._name, self.id],
            "predecessor": predecessor,
            "result": result,
            "reason_code": reason_code,
            "reason_note": note,
            "distribution_state": self.distribution_id.state,
            "original_event": original_event.id if original_event else False,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _require_pre_lock_disposition(self):
        self.ensure_one()
        if self.state not in {"scheduled", "ready"}:
            raise ValidationError(_("Only active entitlements can receive this disposition."))
        if self.distribution_id.state not in {"draft", "open"}:
            raise ValidationError(_("Entitlement dispositions are only available before member lock."))
        if self._has_stock_fulfillment():
            raise ValidationError(_("An entitlement with stock fulfillment cannot receive this disposition."))

    def _find_idempotent_disposition(self, operation_key, payload_hash):
        event = self.env["csa.entitlement.operator.event"].sudo().search([
            ("operation_key", "=", operation_key),
        ], limit=1)
        if event and event.payload_hash != payload_hash:
            raise ValidationError(_("This operation was already recorded with different evidence."))
        return event

    def _accept_disposition(self, event_type, result_state, reason_code, note):
        self.ensure_one()
        self._require_manager_authority()
        note = self._validate_reason(reason_code, note, self._DISPOSITION_REASONS)
        operation_key = f"entitlement:{self.id}:{result_state}"
        existing = self.env["csa.entitlement.operator.event"].sudo().search([
            ("operation_key", "=", operation_key),
        ], limit=1)
        predecessor = existing.predecessor_state if existing else self.state
        payload_hash = self._disposition_payload_hash(
            event_type, predecessor, result_state, reason_code, note
        )
        event = self._find_idempotent_disposition(operation_key, payload_hash)
        if event:
            if event.entitlement_id != self or self.state != result_state:
                raise ValidationError(_("Disposition evidence does not match the entitlement state."))
            return event
        self._require_pre_lock_disposition()
        event = self.env["csa.entitlement.operator.event"]._create_authorized({
            "entitlement_id": self.id,
            "event_type": event_type,
            "predecessor_state": predecessor,
            "result_state": result_state,
            "reason_code": reason_code,
            "reason_note": note,
            "distribution_state": self.distribution_id.state,
            "operation_key": operation_key,
            "payload_hash": payload_hash,
            "recorded_by_id": self.env.user.id,
            "recorded_at": fields.Datetime.now(),
        })
        self._write_authorized({"state": result_state})
        return event

    def action_accept_skip(self, reason_code, note=False):
        return self._accept_disposition("skip_accepted", "skipped", reason_code, note)

    def _open_disposition_wizard(self, operation):
        self.ensure_one()
        self._require_manager_authority()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'csa.entitlement.disposition.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_entitlement_id': self.id,
                'default_operation': operation,
            },
        }

    def action_open_skip_wizard(self):
        return self._open_disposition_wizard('skip')

    def action_open_donation_intent_wizard(self):
        return self._open_disposition_wizard('donation_intent')

    def action_open_reverse_disposition_wizard(self):
        return self._open_disposition_wizard('reverse')

    def action_accept_donation_intent(self, reason_code, note=False):
        return self._accept_disposition("donation_intent_accepted", "donation_intent", reason_code, note)

    def action_reverse_disposition(self, reason_code, note=False):
        self.ensure_one()
        self._require_manager_authority()
        note = self._validate_reason(reason_code, note, self._REVERSAL_REASONS)
        event_model = self.env["csa.entitlement.operator.event"].sudo()
        active_event = event_model.search([
            ("entitlement_id", "=", self.id),
            ("event_type", "in", ["skip_accepted", "donation_intent_accepted"]),
            ("reversed_by_id", "=", False),
        ], order="id desc", limit=1)
        if not active_event:
            prior_reversal = event_model.search([
                ("entitlement_id", "=", self.id),
                ("event_type", "=", "disposition_reversed"),
            ], order="id desc", limit=1)
            if not prior_reversal:
                raise ValidationError(_("This entitlement has no reversible active disposition."))
            original_event = prior_reversal.reverses_event_id
            operation_key = f"entitlement-event:{original_event.id}:reversal"
            payload_hash = self._disposition_payload_hash(
                "disposition_reversed", original_event.result_state,
                original_event.predecessor_state, reason_code, note, original_event,
            )
            event = self._find_idempotent_disposition(operation_key, payload_hash)
            if event and event.entitlement_id == self and self.state == original_event.predecessor_state:
                return event
            raise ValidationError(_("Reversal evidence does not match the entitlement state."))
        if self.state != active_event.result_state:
            raise ValidationError(_("This entitlement has no reversible active disposition."))
        if self.distribution_id.state not in {"draft", "open"} or self._has_stock_fulfillment():
            raise ValidationError(_("A disposition can be reversed only before member lock and stock fulfillment."))
        operation_key = f"entitlement-event:{active_event.id}:reversal"
        payload_hash = self._disposition_payload_hash(
            "disposition_reversed", self.state, active_event.predecessor_state,
            reason_code, note, active_event,
        )
        event = self._find_idempotent_disposition(operation_key, payload_hash)
        if event:
            if self.state != active_event.predecessor_state:
                raise ValidationError(_("Reversal evidence does not match the entitlement state."))
            return event
        event = self.env["csa.entitlement.operator.event"]._create_authorized({
            "entitlement_id": self.id,
            "event_type": "disposition_reversed",
            "predecessor_state": self.state,
            "result_state": active_event.predecessor_state,
            "reason_code": reason_code,
            "reason_note": note,
            "distribution_state": self.distribution_id.state,
            "operation_key": operation_key,
            "payload_hash": payload_hash,
            "reverses_event_id": active_event.id,
            "recorded_by_id": self.env.user.id,
            "recorded_at": fields.Datetime.now(),
        })
        self._write_authorized({"state": active_event.predecessor_state})
        return event

    def action_mark_ready(self):
        self._require_manager_authority()
        return super().action_mark_ready()

    def action_mark_delivered(self):
        raise AccessError(_("Entitlements are delivered only by the authorized stock handoff action."))


class CsaEntitlementOperatorEvent(models.Model):
    _name = "csa.entitlement.operator.event"
    _description = "CSA Entitlement Operator Event"
    _order = "recorded_at, id"
    _check_company_auto = True

    entitlement_id = fields.Many2one("csa.entitlement", required=True, readonly=True, ondelete="restrict", check_company=True, index=True)
    distribution_id = fields.Many2one(related="entitlement_id.distribution_id", store=True, readonly=True, index=True)
    company_id = fields.Many2one(related="entitlement_id.company_id", store=True, readonly=True, index=True)
    event_type = fields.Selection([
        ("skip_accepted", "Skip Accepted"),
        ("donation_intent_accepted", "Donation Intent Accepted"),
        ("disposition_reversed", "Disposition Reversed"),
    ], required=True, readonly=True, index=True)
    predecessor_state = fields.Selection([
        ("scheduled", "Scheduled"),
        ("ready", "Ready"),
        ("skipped", "Skipped"),
        ("donation_intent", "Donation Intent"),
    ], required=True, readonly=True)
    result_state = fields.Selection([
        ("scheduled", "Scheduled"),
        ("ready", "Ready"),
        ("skipped", "Skipped"),
        ("donation_intent", "Donation Intent"),
    ], required=True, readonly=True)
    reason_code = fields.Char(required=True, readonly=True)
    reason_note = fields.Char(readonly=True)
    distribution_state = fields.Char(required=True, readonly=True)
    operation_key = fields.Char(required=True, readonly=True, index=True)
    payload_hash = fields.Char(required=True, readonly=True)
    reverses_event_id = fields.Many2one("csa.entitlement.operator.event", readonly=True, ondelete="restrict")
    reversed_by_id = fields.Many2one("csa.entitlement.operator.event", readonly=True, ondelete="restrict")
    recorded_by_id = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict")
    recorded_at = fields.Datetime(required=True, readonly=True)

    _operation_key_uniq = models.Constraint(
        "UNIQUE(operation_key)", "An entitlement operator operation can be recorded only once."
    )

    @api.model_create_multi
    def create(self, values_list):
        raise AccessError(_("Entitlement operator events are append-only authorized evidence."))

    def write(self, values):
        raise AccessError(_("Entitlement operator events are immutable."))

    def unlink(self):
        raise AccessError(_("Entitlement operator events are immutable."))

    @api.model
    def _create_authorized(self, values):
        entitlement = self.env["csa.entitlement"].browse(values.get("entitlement_id")).exists()
        if not entitlement or entitlement.company_id != self.env.company:
            raise ValidationError(_("Operator evidence requires an accessible entitlement."))
        reverse = self.browse(values.get("reverses_event_id")).exists()
        if reverse:
            if reverse.entitlement_id != entitlement or reverse.reversed_by_id:
                raise ValidationError(_("An entitlement event can be reversed only once."))
        existing = self.sudo().search([("operation_key", "=", values["operation_key"])], limit=1)
        if existing:
            if existing.payload_hash != values["payload_hash"]:
                raise ValidationError(_("Entitlement operation evidence conflicts with the prior retry."))
            return existing
        event = super(CsaEntitlementOperatorEvent, self.sudo()).create([values])
        if reverse:
            super(CsaEntitlementOperatorEvent, reverse.sudo()).write({"reversed_by_id": event.id})
        return event
