"""Exact-owner scalar reads. No portal CSA ACL or business write authority."""
import re


from odoo import api, models
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain
from odoo.tools import SQL

PAGE_SIZE = 20
MAX_PAGE = 1000
WINDOW = PAGE_SIZE * MAX_PAGE
MAX_ID = 2147483647


def normalized_page(page):
    if isinstance(page, bool) or not re.fullmatch(r"[1-9][0-9]{0,3}", str(page)):
        raise ValidationError("Invalid CSA page")
    number = int(page)
    if number > MAX_PAGE:
        raise ValidationError("Invalid CSA page")
    return number


def normalized_id(value):
    if type(value) is not int or not 0 < value <= MAX_ID:
        raise ValidationError("Invalid CSA reference")
    return value


class CsaEntitlement(models.Model):
    _inherit = "csa.entitlement"

    @api.model
    def _member_portal_scope(self):
        return self._member_action_scope()

    @api.model
    def _member_membership_domain(self, partner_id, company_id):
        return [
            ("partner_id", "=", partner_id), ("company_id", "=", company_id),
            ("season_id.company_id", "=", company_id),
            ("share_plan_id.company_id", "=", company_id),
            ("drop_site_id.company_id", "=", company_id),
            ("share_plan_id.default_drop_site_id.company_id", "=", company_id),
        ]

    @api.model
    def _member_membership_coherent(self, membership, partner_id, company_id):
        parents = (membership, membership.season_id, membership.share_plan_id,
                   membership.drop_site_id, membership.share_plan_id.default_drop_site_id)
        return (
            membership.partner_id.id == partner_id
            and all(parent.company_id.id == company_id for parent in parents)
            and membership.season_id == membership.share_plan_id.season_id
        )

    @api.model
    def _member_entitlement_coherent(self, record, partner_id, company_id):
        return (
            self._member_membership_coherent(record.membership_id, partner_id, company_id)
            and record.company_id.id == company_id
            and record.distribution_id.company_id.id == company_id
            and record.drop_site_id.company_id.id == company_id
            and record.effective_drop_site_id.company_id.id == company_id
            and (not record.drop_site_override_id or record.drop_site_override_id.company_id.id == company_id)
            and record.distribution_id.season_id == record.membership_id.season_id
        )

    @api.model
    def _member_membership_scalars(self, record):
        return {
            "reference": f"/my/csa/memberships/{record.id}", "state": record.state,
            "start_date": str(record.start_date), "season_name": str(record.season_id.name),
            "season_date_start": str(record.season_id.date_start),
            "season_date_end": str(record.season_id.date_end),
            "share_plan_name": str(record.share_plan_id.name),
            "default_site_name": str(record.drop_site_id.name),
        }

    @api.model
    def _member_entitlement_scalars(self, record):
        result = {
            "reference": f"/my/csa/entitlements/{record.id}",
            "distribution_date": str(record.distribution_date),
            "distribution_state": record.distribution_id.state,
            "membership_state": record.membership_id.state,
            "season_name": str(record.membership_id.season_id.name),
            "share_plan_name": str(record.membership_id.share_plan_id.name),
            "effective_site_name": str(record.effective_drop_site_id.name),
            "entitlement_state": record.state,
            "outcome_label": str(record._member_portal_outcome_label()),
            "action_availability": "unavailable",
        }
        policy = record.distribution_id.member_policy_id
        if policy and policy._valid_for(record):
            from odoo.addons.csa_distribution.models.csa_member_policy import cutoff_display

            now = self.env['csa.member.action.policy']._utc_now()
            allowed = [action for action in ('skip', 'donation_intent')
                       if not record._member_action_denial(action, policy.revision, now)]
            result.update(action_availability=','.join(allowed) or 'unavailable',
                          policy_revision=policy.revision, business_tz=policy.business_tz,
                          skip_cutoff_display=cutoff_display(policy.skip_cutoff_utc, policy.business_tz)[0] or 'Unavailable',
                          donation_intent_cutoff_display=cutoff_display(policy.donation_intent_cutoff_utc, policy.business_tz)[0] or 'Unavailable')
        return result

    @api.model
    def _member_confirmation(self, entitlement_id):
        record = self._member_action_target(entitlement_id, self._member_action_scope())
        policy = record.distribution_id.member_policy_id
        if not policy or not policy._valid_for(record):
            return None
        now = record.env['csa.member.action.policy']._utc_now()
        from odoo.addons.csa_distribution.models.csa_member_policy import cutoff_display

        return {'revision': policy.revision, 'business_tz': policy.business_tz,
                'actions': [{'action': action, 'denial': record._member_action_denial(action, policy.revision, now),
                             'cutoff': cutoff_display(policy[action + '_cutoff_utc'], policy.business_tz)[0] or 'Unavailable'}
                            for action in ('skip', 'donation_intent')]}

    @api.model
    def _member_entitlement_domain(self, partner_id, company_id, filter=None):
        domain = [("membership_id." + key, operator, value)
                  for key, operator, value in self._member_membership_domain(partner_id, company_id)]
        domain += [
            ("company_id", "=", company_id), ("distribution_id.company_id", "=", company_id),
            ("drop_site_id.company_id", "=", company_id),
            ("effective_drop_site_id.company_id", "=", company_id),
        ]
        # Generated commitments only. Past, cancelled, completed and dispositions
        # are history; draft upcoming commitments are explicitly tentative.
        domain = Domain(domain) & (
            Domain("drop_site_override_id", "=", False)
            | Domain("drop_site_override_id.company_id", "=", company_id)
        )
        if filter is None:
            return domain
        upcoming = self._member_portal_upcoming_domain()
        return domain & (upcoming if filter == "upcoming" else ~upcoming)

    @api.model
    def _member_projection_sql_field(self, model, query, path):
        # Paths are fixed below, never request inputs. Native joins and field SQL
        # preserve identifiers and to_flush metadata for pending ORM changes.
        alias = model._table
        parts = path.split(".")
        for name in parts[:-1]:
            model, alias = model._fields[name].join(model, alias, query)
        return model._field_to_sql(alias, parts[-1], query)

    @api.model
    def _member_coherent_search(self, model, domain, order, comparisons):
        # Ordinary domains cannot compare two related field values. Add only
        # these fixed equalities to Odoo's lazy Query BEFORE its SQL LIMIT.
        # No raw cursor, unbounded Python scan, stored flag or business write.
        query = model._search(domain, order=order, limit=WINDOW + 1)
        if query.is_empty():
            return model.browse()
        for left, right in comparisons:
            query.add_where(SQL(
                "%s = %s", self._member_projection_sql_field(model, query, left),
                self._member_projection_sql_field(model, query, right),
            ))
        return model.browse(query)

    @api.model
    def _member_projection_records(self, mode, scope, filter, target_id):
        _, company_id = scope
        # Discard ALL request context; sudo search is fixed owner/company authority
        # evaluation, not a caller-selected browse or model/field/domain API.
        service = self.with_context({"allowed_company_ids": [company_id], "active_test": False,
                                     "lang": "en_US"}).sudo()
        memberships = service.env["csa.membership"]
        membership_domain = self._member_membership_domain(*scope)
        if mode in {"membership", "memberships"}:
            domain = membership_domain
            if target_id is not None:
                domain = domain + [("id", "=", target_id)]
            records = service._member_coherent_search(
                memberships, domain, "start_date desc, id desc",
                (("season_id", "share_plan_id.season_id"),),
            )
            return records, len(records) > WINDOW
        domain = service._member_entitlement_domain(*scope, filter if mode == "entitlements" else None)
        if target_id is not None:
            field = "id" if mode == "entitlement" else "membership_id"
            domain = Domain(domain) & Domain(field, "=", target_id)
        order = "distribution_date, id" if filter == "upcoming" else "distribution_date desc, id desc"
        records = service._member_coherent_search(service, domain, order, (
            ("membership_id.season_id", "membership_id.share_plan_id.season_id"),
            ("distribution_id.season_id", "membership_id.season_id"),
        ))
        return records, len(records) > WINDOW

    @api.model
    def _member_portal_projection(self, mode="memberships", page=1, filter="upcoming", target_id=None):
        page = normalized_page(page)
        if mode not in {"memberships", "membership", "entitlements", "entitlement"}:
            raise ValidationError("Invalid CSA view")
        if filter not in {"upcoming", "history"}:
            raise ValidationError("Invalid CSA filter")
        if target_id is not None:
            normalized_id(target_id)
        if mode in {"membership", "entitlement"} and target_id is None:
            raise ValidationError("Invalid CSA reference")
        scope = self._member_portal_scope()
        result = {"available": bool(scope), "items": [], "window_count": 0,
                  "additional_history": False, "page": page, "filter": filter}
        if not scope:
            return result
        records, boundary = self._member_projection_records(mode, scope, filter, target_id)
        result["additional_history"] = boundary
        records = records[:WINDOW]
        result["window_count"] = len(records)
        projector = self._member_membership_scalars if mode.startswith("membership") else self._member_entitlement_scalars
        offset = (page - 1) * PAGE_SIZE
        result["items"] = [projector(record) for record in records[offset:offset + PAGE_SIZE]]
        return result
