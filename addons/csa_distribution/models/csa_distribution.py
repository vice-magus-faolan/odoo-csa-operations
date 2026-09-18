from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class CsaDistribution(models.Model):
    _name = "csa.distribution"
    _description = "CSA Distribution"
    _order = "distribution_date, id"
    _check_company_auto = True

    season_id = fields.Many2one("csa.season", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="season_id.company_id", store=True, index=True)
    distribution_date = fields.Date(required=True, index=True)
    state = fields.Selection([
        ("draft", "Draft"),
        ("open", "Open"),
        ("member_locked", "Member Locked"),
        ("operations_frozen", "Operations Frozen"),
        ("in_progress", "In Progress"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ], required=True, default="draft", index=True)

    _season_date_uniq = models.Constraint("UNIQUE(season_id, distribution_date)", "A season can have only one distribution on a date.")

    @api.model
    def _reject_state_context_default(self):
        if "default_state" in self.env.context:
            raise AccessError(_("CSA distribution state requires an authorized transition action."))

    @api.model
    def default_get(self, fields_list):
        self._reject_state_context_default()
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        self._reject_state_context_default()
        for values in values_list:
            if "state" in values:
                raise AccessError(_("CSA distribution state requires an authorized transition action."))
        return super().create(values_list)

    def write(self, values):
        if "state" in values:
            raise AccessError(_("CSA distribution state requires an authorized transition action."))
        return super().write(values)

    def _write_authorized(self, values):
        return super().write(values)

    def _transition(self, expected_state, next_state):
        for distribution in self:
            if distribution.state != expected_state:
                raise ValidationError(_("This distribution is not in the required state for that transition."))
            distribution._write_authorized({"state": next_state})
        return True

    def action_open(self):
        return self._transition("draft", "open")

    def action_lock_members(self):
        return self._transition("open", "member_locked")

    def action_freeze_operations(self):
        return self._transition("member_locked", "operations_frozen")

    def action_start(self):
        return self._transition("operations_frozen", "in_progress")

    def action_complete(self):
        return self._transition("in_progress", "completed")

    def action_cancel(self):
        eligible_states = {"draft", "open", "member_locked", "operations_frozen"}
        for distribution in self:
            if distribution.state == "cancelled":
                continue
            if distribution.state not in eligible_states:
                raise ValidationError(_("Only a not-yet-started distribution can be cancelled."))
            self.env["csa.entitlement"].search([
                ("distribution_id", "=", distribution.id),
                ("state", "in", ["scheduled", "ready"]),
            ])._cancel_for_authorized_distribution()
            distribution._write_authorized({"state": "cancelled"})
        return True


class CsaMembership(models.Model):
    _inherit = "csa.membership"

    entitlement_ids = fields.One2many("csa.entitlement", "membership_id")
    entitlement_count = fields.Integer(compute="_compute_entitlement_count")

    def _compute_entitlement_count(self):
        for membership in self:
            membership.entitlement_count = len(membership.entitlement_ids)

    def _generate_entitlements(self):
        entitlement_model = self.env["csa.entitlement"]
        for membership in self.filtered(lambda record: record.state == "active"):
            distributions = self.env["csa.distribution"].search([
                ("season_id", "=", membership.season_id.id),
                ("distribution_date", ">=", membership.start_date),
                ("state", "in", ["draft", "open"]),
            ], order="distribution_date, id")
            existing_distribution_ids = set(entitlement_model.search([
                ("membership_id", "=", membership.id),
                ("distribution_id", "in", distributions.ids),
            ]).mapped("distribution_id").ids)
            values = [{
                "membership_id": membership.id,
                "distribution_id": distribution.id,
                "drop_site_id": membership.drop_site_id.id,
            } for distribution in distributions if distribution.id not in existing_distribution_ids]
            if values:
                entitlement_model._create_from_membership_generation(values)
        return True

    def action_cancel(self):
        result = super().action_cancel()
        self.env["csa.entitlement"].search([
            ("membership_id", "in", self.ids),
            ("state", "in", ["scheduled", "ready"]),
        ])._cancel_for_authorized_membership()
        return result


class CsaEntitlement(models.Model):
    _name = "csa.entitlement"
    _description = "CSA Dated Entitlement"
    _order = "distribution_date, id"
    _check_company_auto = True

    membership_id = fields.Many2one("csa.membership", required=True, ondelete="restrict", check_company=True, index=True)
    distribution_id = fields.Many2one("csa.distribution", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="distribution_id.company_id", store=True, index=True)
    distribution_date = fields.Date(related="distribution_id.distribution_date", store=True, index=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    drop_site_override_id = fields.Many2one("csa.drop.site", ondelete="restrict", check_company=True)
    effective_drop_site_id = fields.Many2one("csa.drop.site", compute="_compute_effective_drop_site", store=True, check_company=True)
    drop_site_override_reason = fields.Char(readonly=True)
    drop_site_override_by_id = fields.Many2one("res.users", readonly=True)
    drop_site_override_at = fields.Datetime(readonly=True)
    state = fields.Selection([
        ("scheduled", "Scheduled"),
        ("ready", "Ready"),
        ("delivered", "Delivered"),
        ("missed", "Missed"),
        ("cancelled", "Cancelled"),
    ], required=True, default="scheduled", index=True)

    _membership_distribution_uniq = models.Constraint("UNIQUE(membership_id, distribution_id)", "A membership can have only one primary entitlement for a distribution.")
    _GENERIC_CREATE_PROTECTED_FIELDS = frozenset({
        "membership_id", "distribution_id", "drop_site_id", "state",
        "effective_drop_site_id", "drop_site_override_id", "drop_site_override_reason",
        "drop_site_override_by_id", "drop_site_override_at",
    })
    _GENERIC_WRITE_PROTECTED_FIELDS = _GENERIC_CREATE_PROTECTED_FIELDS | frozenset({
        "membership_id", "distribution_id", "drop_site_id",
    })

    @api.model
    def _protected_context_default_keys(self):
        return {f"default_{field_name}" for field_name in self._GENERIC_CREATE_PROTECTED_FIELDS}

    @api.model
    def _reject_protected_context_defaults(self):
        if self._protected_context_default_keys().intersection(self.env.context):
            raise AccessError(_("CSA entitlement lifecycle and drop-site exception defaults require an authorized action."))

    @api.model
    def default_get(self, fields_list):
        self._reject_protected_context_defaults()
        return super().default_get(fields_list)

    @api.model_create_multi
    def create(self, values_list):
        self._reject_protected_context_defaults()
        for values in values_list:
            self._reject_generic_create_protected_fields(values)
        return super().create(values_list)

    @api.model
    def _sanitized_protected_context(self):
        protected_keys = self._protected_context_default_keys()
        return {
            key: value for key, value in self.env.context.items()
            if key not in protected_keys
        }

    @api.model
    def _validate_membership_generation_values(self, values_list):
        for values in values_list:
            identity_fields = {"membership_id", "distribution_id", "drop_site_id"}
            if identity_fields.difference(values):
                raise ValidationError(_("Membership generation requires complete entitlement identity."))
            membership = self.env["csa.membership"].browse(values["membership_id"]).exists()
            distribution = self.env["csa.distribution"].browse(values["distribution_id"]).exists()
            drop_site = self.env["csa.drop.site"].browse(values["drop_site_id"]).exists()
            if not membership or not distribution or not drop_site:
                raise ValidationError(_("Membership generation requires existing entitlement records."))
            if membership.state != "active":
                raise ValidationError(_("Only active memberships can generate entitlements."))
            if membership.start_date > distribution.distribution_date:
                raise ValidationError(_("A membership cannot generate an entitlement before its start date."))
            if distribution.state not in {"draft", "open"}:
                raise ValidationError(_("Entitlements can only be generated for draft or open distributions."))
            if (
                membership.company_id != distribution.company_id
                or membership.season_id != distribution.season_id
            ):
                raise ValidationError(_("Membership generation requires the same company and season."))
            if drop_site.company_id != membership.company_id or drop_site != membership.drop_site_id:
                raise ValidationError(_("Membership generation must use the membership default drop site."))

    @api.model_create_multi
    def _create_from_membership_generation(self, values_list):
        # Private methods are not callable through RPC; this is the sole identity-create boundary.
        self._validate_membership_generation_values(values_list)
        sanitized_self = self.with_context(self._sanitized_protected_context())
        return super(CsaEntitlement, sanitized_self).create(values_list)

    def write(self, values):
        self._reject_generic_write_protected_fields(values)
        return super().write(values)

    @api.model
    def _reject_generic_create_protected_fields(self, values):
        protected_fields = self._GENERIC_CREATE_PROTECTED_FIELDS.intersection(values)
        if protected_fields:
            raise AccessError(_("CSA entitlement lifecycle and drop-site exception fields require an authorized action."))

    @api.model
    def _reject_generic_write_protected_fields(self, values):
        protected_fields = self._GENERIC_WRITE_PROTECTED_FIELDS.intersection(values)
        if protected_fields:
            raise AccessError(_("CSA entitlement lifecycle and identity fields require an authorized action."))

    def _write_authorized(self, values):
        return super().write(values)

    def _require_manager_authority(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can authorize drop-site exceptions."))

    def _cancel_for_authorized_distribution(self):
        return self._write_authorized({"state": "cancelled"})

    def _cancel_for_authorized_membership(self):
        return self._write_authorized({"state": "cancelled"})

    @api.depends("drop_site_id", "drop_site_override_id")
    def _compute_effective_drop_site(self):
        for entitlement in self:
            entitlement.effective_drop_site_id = entitlement.drop_site_override_id or entitlement.drop_site_id

    @api.constrains("membership_id", "distribution_id")
    def _check_membership_distribution_company(self):
        for entitlement in self:
            if entitlement.membership_id.company_id != entitlement.distribution_id.company_id:
                raise ValidationError(_("An entitlement membership and distribution must belong to the same company."))
            if entitlement.membership_id.season_id != entitlement.distribution_id.season_id:
                raise ValidationError(_("An entitlement membership and distribution must belong to the same season."))

    def action_set_drop_site_override(self, drop_site, reason):
        self._require_manager_authority()
        if isinstance(drop_site, int):
            drop_site = self.env["csa.drop.site"].browse(drop_site)
        if not drop_site.exists():
            raise ValidationError(_("A valid drop site is required for an override."))
        for entitlement in self:
            if entitlement.state not in {"scheduled", "ready"} or entitlement.distribution_id.state not in {"draft", "open"}:
                raise ValidationError(_("Drop-site overrides are only allowed before member lock."))
            if not reason:
                raise ValidationError(_("A drop-site override requires a recorded reason."))
            if drop_site.company_id != entitlement.company_id:
                raise ValidationError(_("A drop-site override must belong to the entitlement company."))
            changed_at = fields.Datetime.now()
            entitlement._write_authorized({
                "drop_site_override_id": drop_site.id,
                "drop_site_override_reason": reason,
                "drop_site_override_by_id": self.env.user.id,
                "drop_site_override_at": changed_at,
            })
            self.env["csa.drop.site.override.audit"].sudo().create({
                "entitlement_id": entitlement.id,
                "drop_site_id": drop_site.id,
                "reason": reason,
                "changed_by_id": self.env.user.id,
                "changed_at": changed_at,
            })
        return True

    def action_mark_ready(self):
        for entitlement in self:
            if entitlement.state != "scheduled":
                raise ValidationError(_("Only scheduled entitlements can become ready."))
            entitlement._write_authorized({"state": "ready"})
        return True

    def action_mark_delivered(self):
        for entitlement in self:
            if entitlement.state != "ready":
                raise ValidationError(_("Only ready entitlements can be delivered."))
            entitlement._write_authorized({"state": "delivered"})
        return True


class CsaDropSiteOverrideAudit(models.Model):
    _name = "csa.drop.site.override.audit"
    _description = "CSA Drop-site Override Audit"
    _order = "changed_at, id"
    _check_company_auto = True

    entitlement_id = fields.Many2one("csa.entitlement", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="entitlement_id.company_id", store=True, index=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    reason = fields.Char(required=True, readonly=True)
    changed_by_id = fields.Many2one("res.users", required=True, readonly=True, ondelete="restrict")
    changed_at = fields.Datetime(required=True, readonly=True)

    @api.model_create_multi
    def create(self, values_list):
        if not self.env.su:
            raise AccessError(_("Drop-site override audit records are append-only server evidence."))
        return super().create(values_list)

    def write(self, values):
        raise AccessError(_("Drop-site override audit records are immutable."))

    def unlink(self):
        raise AccessError(_("Drop-site override audit records are immutable."))
