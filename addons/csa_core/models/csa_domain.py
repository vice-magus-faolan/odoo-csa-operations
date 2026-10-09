from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError


class CsaSeason(models.Model):
    _name = "csa.season"
    _description = "CSA Season"
    _order = "date_start desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    date_start = fields.Date(required=True)
    date_end = fields.Date(required=True)
    state = fields.Selection([
        ("draft", "Draft"),
        ("active", "Active"),
        ("closed", "Closed"),
    ], required=True, default="draft", index=True)

    @api.constrains("date_start", "date_end")
    def _check_dates(self):
        for season in self:
            if season.date_end < season.date_start:
                raise ValidationError(_("A CSA season cannot end before it starts."))


class CsaDropSite(models.Model):
    _name = "csa.drop.site"
    _description = "CSA Drop Site"
    _order = "name, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    company_id = fields.Many2one("res.company", required=True, index=True, default=lambda self: self.env.company)
    address_id = fields.Many2one("res.partner", string="Address", check_company=True)
    host_partner_id = fields.Many2one("res.partner", string="Host", check_company=True)
    capacity = fields.Integer(default=0, help="Zero means that site capacity is not constrained in Cycle 1.")
    active = fields.Boolean(default=True)

    def write(self, values):
        self.check_access("write")
        # Company is creation-time site identity, even before references exist.
        # A referenced-only search is unsafe against concurrent link creation
        # and a member's REPEATABLE READ snapshot. No supported writer may
        # change this parent, so every consumer observes the same company.
        if "company_id" in values and any(
            values["company_id"] != site.company_id.id for site in self
        ):
            raise ValidationError(_("A CSA drop site's company is immutable. Create a new site for another company."))
        return super().write(values)

    @api.constrains("capacity")
    def _check_capacity(self):
        for site in self:
            if site.capacity < 0:
                raise ValidationError(_("Drop-site capacity cannot be negative."))


class CsaSharePlan(models.Model):
    _name = "csa.share.plan"
    _description = "CSA Share Plan"
    _order = "season_id, name, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    season_id = fields.Many2one("csa.season", required=True, ondelete="restrict", check_company=True, index=True)
    company_id = fields.Many2one(related="season_id.company_id", store=True, index=True)
    default_drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True)
    capacity = fields.Integer(default=0, help="Zero means that plan capacity is not constrained in Cycle 1.")
    active = fields.Boolean(default=True)

    _name_season_uniq = models.Constraint("UNIQUE(name, season_id)", "A share-plan name must be unique within a season.")

    @api.constrains("capacity")
    def _check_capacity(self):
        for plan in self:
            if plan.capacity < 0:
                raise ValidationError(_("Share-plan capacity cannot be negative."))

    @api.constrains("season_id", "default_drop_site_id")
    def _check_drop_site_company(self):
        for plan in self:
            if plan.default_drop_site_id.company_id != plan.company_id:
                raise ValidationError(_("A share plan and its default drop site must belong to the same company."))


class CsaMembership(models.Model):
    _name = "csa.membership"
    _description = "CSA Membership"
    _order = "start_date desc, id desc"
    _check_company_auto = True

    partner_id = fields.Many2one("res.partner", required=True, ondelete="restrict", check_company=True, index=True)
    share_plan_id = fields.Many2one("csa.share.plan", required=True, ondelete="restrict", check_company=True, index=True)
    season_id = fields.Many2one(related="share_plan_id.season_id", store=True, index=True)
    company_id = fields.Many2one(related="share_plan_id.company_id", store=True, index=True)
    drop_site_id = fields.Many2one("csa.drop.site", required=True, ondelete="restrict", check_company=True, default=lambda self: self._default_drop_site_id())
    start_date = fields.Date(required=True, default=fields.Date.today, index=True)
    state = fields.Selection([
        ("active", "Active"),
        ("cancelled", "Cancelled"),
        ("completed", "Completed"),
    ], required=True, default="active", index=True)
    capacity_override = fields.Boolean(default=False, readonly=True)
    capacity_override_reason = fields.Char(readonly=True)
    capacity_override_by_id = fields.Many2one("res.users", readonly=True, ondelete="restrict")
    capacity_override_at = fields.Datetime(readonly=True)

    _GENERIC_WRITE_PROTECTED_FIELDS = frozenset({
        "state", "capacity_override", "capacity_override_reason",
        "capacity_override_by_id", "capacity_override_at",
    })

    @api.model
    def _protected_context_default_keys(self):
        return {f"default_{field_name}" for field_name in self._GENERIC_WRITE_PROTECTED_FIELDS}

    @api.model
    def _reject_protected_context_defaults(self):
        if self._protected_context_default_keys().intersection(self.env.context):
            raise AccessError(_("CSA membership lifecycle and capacity exception defaults require an authorized action."))

    @api.model
    def _sanitized_protected_context(self):
        protected_keys = self._protected_context_default_keys()
        return {
            key: value for key, value in self.env.context.items()
            if key not in protected_keys
        }

    @api.model
    def default_get(self, fields_list):
        self._reject_protected_context_defaults()
        return super().default_get(fields_list)

    @api.model
    def _reject_generic_write_protected_fields(self, values):
        protected_fields = self._GENERIC_WRITE_PROTECTED_FIELDS.intersection(values)
        if protected_fields:
            raise AccessError(_("CSA membership lifecycle and capacity exception fields require an authorized action."))

    def _require_manager_authority(self):
        if not self.env.user.has_group("csa_core.group_csa_manager"):
            raise AccessError(_("Only CSA managers can authorize capacity exceptions."))

    @api.model
    def _default_drop_site_id(self):
        plan_id = self.env.context.get("default_share_plan_id")
        return self.env["csa.share.plan"].browse(plan_id).default_drop_site_id.id if plan_id else False

    @api.model_create_multi
    def create(self, values_list):
        self._reject_protected_context_defaults()
        for values in values_list:
            self._reject_generic_write_protected_fields(values)
            if not values.get("drop_site_id") and values.get("share_plan_id"):
                values["drop_site_id"] = self.env["csa.share.plan"].browse(
                    values["share_plan_id"]
                ).default_drop_site_id.id
        return super().create(values_list)

    def write(self, values):
        self._reject_generic_write_protected_fields(values)
        return super().write(values)

    def _write_authorized(self, values):
        return super().write(values)

    @api.model
    def action_create_capacity_override(self, values, reason):
        self._require_manager_authority()
        if not isinstance(values, dict):
            raise ValidationError(_("Capacity exception details must be a mapping."))
        self._reject_generic_write_protected_fields(values)
        if not reason:
            raise ValidationError(_("A capacity override requires a recorded reason."))
        authorized_values = dict(values)
        authorized_values.update({
            "state": "active",
            "capacity_override": True,
            "capacity_override_reason": reason,
            "capacity_override_by_id": self.env.user.id,
            "capacity_override_at": fields.Datetime.now(),
        })
        if not authorized_values.get("drop_site_id") and authorized_values.get("share_plan_id"):
            authorized_values["drop_site_id"] = self.env["csa.share.plan"].browse(
                authorized_values["share_plan_id"]
            ).default_drop_site_id.id
        sanitized_self = self.with_context(self._sanitized_protected_context())
        return super(CsaMembership, sanitized_self).create([authorized_values])

    @api.onchange("share_plan_id")
    def _onchange_share_plan_id(self):
        if self.share_plan_id:
            self.drop_site_id = self.share_plan_id.default_drop_site_id

    @api.constrains("share_plan_id", "drop_site_id")
    def _check_drop_site_company(self):
        for membership in self:
            if membership.drop_site_id.company_id != membership.company_id:
                raise ValidationError(_("A membership and its default drop site must belong to the same company."))

    @api.constrains("capacity_override", "capacity_override_reason")
    def _check_override_reason(self):
        for membership in self:
            if membership.capacity_override and not membership.capacity_override_reason:
                raise ValidationError(_("A capacity override requires a recorded reason."))

    @api.constrains("share_plan_id", "state", "capacity_override")
    def _check_plan_capacity(self):
        for membership in self.filtered(lambda record: record.state == "active" and not record.capacity_override):
            if membership.share_plan_id.capacity:
                active_count = self.search_count([
                    ("share_plan_id", "=", membership.share_plan_id.id),
                    ("state", "=", "active"),
                    ("capacity_override", "=", False),
                ])
                if active_count > membership.share_plan_id.capacity:
                    raise ValidationError(_("The share plan has reached its configured capacity."))

    def action_cancel(self):
        for membership in self:
            if membership.state != "active":
                raise ValidationError(_("Only active memberships can be cancelled."))
            membership._write_authorized({"state": "cancelled"})
        return True
