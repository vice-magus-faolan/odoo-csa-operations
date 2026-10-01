"""Native portal reads and narrowly scoped tokenless member form submissions."""
import re
import uuid

from odoo import http
from odoo.addons.portal.controllers.portal import CustomerPortal, pager
from odoo.exceptions import AccessError, LockError, ValidationError
from odoo.http import request
from odoo.addons.csa_distribution.models.csa_member_request import MemberPayloadConflict, canonical_uuid

from ..models.csa_entitlement import PAGE_SIZE, normalized_page


class CsaPortal(CustomerPortal):
    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        # Render the window count server-side; no CSA JSON-RPC counter/session cache.
        if not counters:
            try:
                projection = request.env["csa.entitlement"]._member_portal_projection()
                values["csa_available"] = projection["available"]
                values["csa_window_count"] = projection["window_count"]
            except AccessError:
                values["csa_available"] = False
        return values

    @http.route()
    def home(self, **kw):
        return self._private(super().home(**kw))

    def _private(self, response):
        response.headers["Cache-Control"] = "private, no-store"
        return response

    def _denied(self, status=404):
        return self._private(request.make_response("CSA page unavailable.", status=status))

    def _inputs(self, page):
        query = request.httprequest.args
        if set(query) - {"page", "filter"} or any(len(query.getlist(key)) != 1 for key in query):
            raise ValidationError("Invalid CSA query")
        if "page" in query and request.httprequest.path.startswith("/my/csa/page/"):
            raise ValidationError("Duplicate CSA page")
        page = normalized_page(query.get("page", page))
        filter = query.get("filter", "upcoming")
        if filter not in {"upcoming", "history"}:
            raise ValidationError("Invalid CSA filter")
        return page, filter

    def _pager(self, projection, url, detail=False):
        result = pager(url, projection["window_count"], page=projection["page"], step=PAGE_SIZE,
                       url_args={"filter": projection["filter"]})
        if detail:
            # Native pager's /page/N route does not apply to fixed detail routes.
            entries = [result[key] for key in ("page", "page_first", "page_previous", "page_next", "page_last")]
            entries += [item for item in result["pages"] if isinstance(item["num"], int)]
            for item in entries:
                item["url"] = f"{url}?page={item['num']}&filter={projection['filter']}"
        return result

    def _values(self):
        values = self._prepare_portal_layout_values()
        values["page_name"] = "csa"
        return values

    @http.route(["/my/csa", "/my/csa/page/<int:page>"], type="http", auth="user",
                methods=["GET"], csrf=True, readonly=True, website=True)
    def csa_list(self, page=1, **kw):
        try:
            page, filter = self._inputs(page)
            model = request.env["csa.entitlement"]
            memberships = model._member_portal_projection("memberships", page, filter)
            entitlements = model._member_portal_projection("entitlements", page, filter)
        except ValidationError:
            return self._denied(400)
        except AccessError:
            return self._denied()
        values = self._values()
        values.update(memberships=memberships, entitlements=entitlements,
                      membership=None, entitlement=None,
                      membership_pager=self._pager(memberships, "/my/csa"),
                      entitlement_pager=self._pager(entitlements, "/my/csa"), csa_filter=filter)
        return self._private(request.render("csa_portal.csa_page", values))

    @http.route("/my/csa/memberships/<int:membership_id>", type="http", auth="user",
                methods=["GET"], csrf=True, readonly=True, website=True)
    def csa_membership(self, membership_id, **kw):
        try:
            page, filter = self._inputs(1)
            model = request.env["csa.entitlement"]
            projection = model._member_portal_projection("membership", target_id=membership_id)
            if not projection["items"]:
                return self._denied()
            entitlements = model._member_portal_projection("entitlements", page, filter, membership_id)
        except ValidationError:
            return self._denied(400)
        except AccessError:
            return self._denied()
        values = self._values()
        membership = projection["items"][0]
        values.update(membership=membership, entitlement=None, memberships=None,
                      entitlements=entitlements, csa_filter=filter,
                      entitlement_pager=self._pager(entitlements, membership["reference"], detail=True))
        return self._private(request.render("csa_portal.csa_page", values))

    @http.route("/my/csa/entitlements/<int:entitlement_id>", type="http", auth="user",
                methods=["GET"], csrf=True, readonly=True, website=True)
    def csa_entitlement(self, entitlement_id, **kw):
        try:
            self._inputs(1)
            projection = request.env["csa.entitlement"]._member_portal_projection(
                "entitlement", target_id=entitlement_id)
        except ValidationError:
            return self._denied(400)
        except AccessError:
            return self._denied()
        if not projection["items"]:
            return self._denied()
        values = self._values()
        values.update(membership=None, entitlement=projection["items"][0],
                      memberships=None, entitlements=None,
                      confirmation=request.env["csa.entitlement"]._member_confirmation(entitlement_id),
                      request_id=str(uuid.uuid4()))
        return self._private(request.render("csa_portal.csa_page", values))

    def _submission(self):
        form = request.httprequest.form
        if request.httprequest.args or request.httprequest.files:
            raise ValidationError('Invalid CSA form')
        if request.httprequest.mimetype != 'application/x-www-form-urlencoded':
            raise ValidationError('Invalid CSA form')
        expected = {'csrf_token', 'request_id', 'action', 'policy_revision'}
        if set(form) != expected or any(len(form.getlist(key)) != 1 for key in form):
            raise ValidationError('Invalid CSA form')
        canonical_uuid(form['request_id'])
        revision = form['policy_revision']
        if not re.fullmatch(r'[1-9][0-9]{0,9}', revision) or int(revision) > 2147483647:
            raise ValidationError('Invalid CSA revision')
        if form['action'] not in {'skip', 'donation_intent'}:
            raise ValidationError('Invalid CSA action')
        return form['action'], form['request_id'], int(revision)

    @http.route('/my/csa/entitlements/<int:entitlement_id>/disposition', type='http', auth='user',
                methods=['POST'], csrf=True, readonly=False, website=True)
    def csa_disposition(self, entitlement_id, **kw):
        try:
            # Controlled HTTP errors complete the request normally. Roll back
            # the entire submission before translating them, including gates,
            # event, disposition and receipt. Serialization errors still escape
            # to Odoo's whole-request retry; legitimate denial receipts persist.
            with request.env.cr.savepoint():
                action, request_id, revision = self._submission()
                reference = request.env['csa.entitlement']._submit_member_disposition(
                    entitlement_id, action, request_id, revision)
        except MemberPayloadConflict:
            return self._private(request.make_response('CSA request identity conflicts. Do not change an existing request.', status=409))
        except LockError:
            return self._private(request.make_response('CSA is busy. No result recorded. Retry the identical request ID.', status=409))
        except ValidationError:
            return self._denied(400)
        except AccessError:
            return self._denied()
        return self._private(request.redirect('/my/csa/receipts/' + reference, code=303))

    @http.route('/my/csa/receipts/<string:receipt_reference>', type='http', auth='user',
                methods=['GET'], csrf=True, readonly=True, website=True)
    def csa_receipt(self, receipt_reference, **kw):
        try:
            if request.httprequest.args:
                raise ValidationError('Invalid CSA receipt query')
            receipt = request.env['csa.entitlement']._get_member_receipt(receipt_reference)
        except ValidationError:
            return self._denied(400)
        except AccessError:
            return self._denied()
        values = self._values()
        values['receipt'] = receipt
        return self._private(request.render('csa_portal.csa_receipt_page', values))
