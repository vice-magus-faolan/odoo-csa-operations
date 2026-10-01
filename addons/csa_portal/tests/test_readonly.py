"""Real non-admin HTTP reads, privacy boundaries and actual Chrome DOM proof."""
import json
from datetime import date, timedelta
from unittest.mock import patch

from lxml import html

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged
from odoo.tests.common import HttpCase

from ..models import csa_entitlement as projection_module

HOSTILE = '<img src=x onerror="window.csaInjected=1"><script>window.csaInjected=1</script>'
MEMBERSHIP_KEYS = {"reference", "state", "start_date", "season_name", "season_date_start",
                   "season_date_end", "share_plan_name", "default_site_name"}
ENTITLEMENT_KEYS = {"reference", "distribution_date", "distribution_state", "membership_state",
                   "season_name", "share_plan_name", "effective_site_name", "entitlement_state",
                   "outcome_label", "action_availability"}


@tagged("post_install", "-at_install", "csa_portal", "csa_portal_http", "csa_portal_browser")
class TestCsaPortalReadonly(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.today = date.today()
        cls.manager = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "SYNTHETIC portal fixture manager", "login": "csa-read-manager",
            "company_id": cls.company.id, "company_ids": [Command.set(cls.company.ids)],
            "group_ids": [Command.set([cls.env.ref(key).id for key in (
                "base.group_user", "csa_core.group_csa_manager", "stock.group_stock_user",
            )])],
        })
        household = cls.env["res.partner"].create({"name": "PRIVATE household", "email": "same@example.invalid"})
        cls.member = cls._user("csa-read-member", household)
        cls.peer = cls._user("csa-read-peer", household)
        cls.season, cls.site, cls.plan = cls._farm(cls.company, HOSTILE)
        cls.distributions = cls.env["csa.distribution"]
        for offset in (-14, -7, 0, 7, 14, 21, 28):
            cls.distributions |= cls.env["csa.distribution"].create({
                "season_id": cls.season.id, "distribution_date": cls.today + timedelta(days=offset),
            })
        cls.distributions.with_user(cls.manager).action_open()
        cls.own = cls._membership(cls.member.partner_id, cls.plan)
        cls.second = cls._membership(cls.member.partner_id, cls.plan)
        cls.foreign = cls._membership(cls.peer.partner_id, cls.plan)
        cls.parent_membership = cls._membership(household, cls.plan)
        cls.child_membership = cls._membership(cls.env["res.partner"].create({
            "name": "PRIVATE child", "parent_id": cls.member.partner_id.id,
            "email": "same@example.invalid",
        }), cls.plan)
        cls.host_membership = cls._membership(cls.env["res.partner"].create({
            "name": "PRIVATE host", "email": "same@example.invalid",
        }), cls.plan)
        cls.site.write({"host_partner_id": cls.host_membership.partner_id.id,
                        "address_id": cls.host_membership.partner_id.id})
        cls.other_company = cls.env["res.company"].create({"name": "PRIVATE other farm"})
        _, _, other_plan = cls._farm(cls.other_company, "PRIVATE other company")
        cls.other_owned = cls._membership(cls.member.partner_id, other_plan)
        cls.env["ir.config_parameter"].sudo().set_param("csa_portal.company_id", cls.company.id)
        cls.entitlement = cls.own.entitlement_ids.filtered(lambda r: r.distribution_date == cls.today)[0]
        cls.peer_entitlement = cls.foreign.entitlement_ids.filtered(lambda r: r.distribution_date == cls.today)[0]
        cls.entitlement.with_user(cls.manager).action_set_drop_site_override(
            cls.env["csa.drop.site"].create({"name": "Own effective site " + HOSTILE}), "PRIVATE audit narrative")

    @classmethod
    def _user(cls, login, household):
        partner = cls.env["res.partner"].create({
            "name": "SYNTHETIC " + login, "parent_id": household.id, "email": "same@example.invalid",
        })
        return cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "SYNTHETIC " + login, "login": login, "partner_id": partner.id,
            "company_id": cls.company.id, "company_ids": [Command.set(cls.company.ids)],
            "group_ids": [Command.set([cls.env.ref("base.group_portal").id])],
        })

    @classmethod
    def _farm(cls, company, name):
        env = cls.env(context={"allowed_company_ids": company.ids})
        season = env["csa.season"].create({
            "name": name, "company_id": company.id, "date_start": cls.today - timedelta(days=30),
            "date_end": cls.today + timedelta(days=365), "state": "active",
        })
        site = env["csa.drop.site"].create({"name": name, "company_id": company.id})
        plan = env["csa.share.plan"].create({
            "name": name, "season_id": season.id, "default_drop_site_id": site.id,
        })
        return season, site, plan

    @classmethod
    def _membership(cls, partner, plan):
        membership = cls.env["csa.membership"].create({
            "partner_id": partner.id, "share_plan_id": plan.id, "start_date": cls.today - timedelta(days=30),
        })
        membership._generate_entitlements()
        return membership

    def _login(self, user=None):
        self.authenticate((user or self.member).login, "test-only-auth-patch")

    def _get(self, url, status=200, **kwargs):
        response = self.url_open(url, allow_redirects=False, **kwargs)
        self.assertEqual(response.status_code, status, response.text[:400])
        if status in {200, 400, 404}:
            self.assertEqual(response.headers.get("Cache-Control"), "private, no-store")
        return response

    def _projection(self, mode="memberships", **kwargs):
        return self.env["csa.entitlement"].with_user(self.member)._member_portal_projection(mode, **kwargs)

    def _links(self, response, category):
        return html.fromstring(response.content).xpath(f"//li[@class='csa-{category}-row']/a/@href")

    def _snapshot(self):
        # Include every stored field, technical timestamps and transient CSA records:
        # detects writes that merely restore their predecessor business value.
        # Native mail.thread queues stock fixture tracking until precommit. Settle
        # callbacks without committing so BEFORE includes the authorized handoff's
        # chatter; AFTER still captures any callback caused by a member read.
        # Recompute batch state first: its deferred tracking must join picking
        # tracking in this callback pass, not be queued after the snapshot.
        self.env.flush_all()
        self.cr.precommit.run()
        self.env.flush_all()
        self.env.invalidate_all()
        names = [name for name in self.env.registry if name.startswith("csa.")]
        names += ["stock.picking", "stock.move", "stock.move.line", "stock.quant", "stock.lot",
                  "stock.picking.batch", "sale.order", "sale.order.line"]
        data = {}
        for name in sorted(names):
            model = self.env[name].sudo().with_context(active_test=False)
            fields = [key for key, field in model._fields.items() if field.store and key != "display_name"]
            data[name] = model.search([], order="id").read(fields)
        tokens = self.env["sale.order"].search([], order="id").read(["access_token"])
        return json.dumps([data, tokens], sort_keys=True, default=str)

    def test_exact_owned_lists_details_and_scalar_allowlist(self):
        self._login()
        response = self._get("/my/csa")
        self.assertEqual(set(self._links(response, "membership")), {
            f"/my/csa/memberships/{self.own.id}", f"/my/csa/memberships/{self.second.id}",
        })
        self.assertEqual(self._projection()["window_count"], 2)
        for record in self._projection()["items"]:
            self.assertEqual(set(record), MEMBERSHIP_KEYS)
            self.assertTrue(all(type(value) is str for value in record.values()))
        for record in self._projection("entitlements")["items"]:
            self.assertEqual(set(record), ENTITLEMENT_KEYS)
            self.assertEqual(record["action_availability"], "unavailable")
        self._get(f"/my/csa/memberships/{self.own.id}")
        detail = self._get(f"/my/csa/entitlements/{self.entitlement.id}")
        self.assertIn("Own effective site", detail.text)
        for private in ("PRIVATE", "same@example.invalid", "audit narrative", "access_token"):
            self.assertNotIn(private, response.text + detail.text)

    def test_foreign_relatives_company_and_missing_are_indistinguishable(self):
        self._login()
        missing = self._get("/my/csa/memberships/2147483647", 404).content
        for membership in (self.foreign, self.parent_membership, self.child_membership,
                           self.host_membership, self.other_owned):
            self.assertEqual(self._get(f"/my/csa/memberships/{membership.id}", 404).content, missing)
        missing_entitlement = self._get("/my/csa/entitlements/2147483647", 404).content
        self.assertEqual(self._get(f"/my/csa/entitlements/{self.peer_entitlement.id}", 404).content, missing_entitlement)
        self._get("/my/csa/entitlements/0", 400)
        self._get("/my/csa/entitlements/99999999999999999999999", 400)

    def test_company_config_and_forged_context_fail_closed(self):
        self._login()
        config = self.env["ir.config_parameter"].sudo()
        for raw in ("", "0", "-1", "1,2", "garbage", str(self.other_company.id), "2147483647"):
            config.set_param("csa_portal.company_id", raw)
            self.assertEqual(self._links(self._get("/my/csa"), "membership"), [])
            self._get(f"/my/csa/memberships/{self.own.id}", 404)
        config.set_param("csa_portal.company_id", self.company.id)
        for query in ("company_id=2", "allowed_company_ids=2", "partner_id=1", "uid=1",
                      "domain=[]", "order=id", "tz=Pacific/Auckland", "access_token=guess"):
            self._get("/my/csa?" + query, 400)
        forged = self.env["csa.entitlement"].with_user(self.member).with_context(
            allowed_company_ids=self.other_company.ids, company_id=self.other_company.id,
            partner_id=self.peer.partner_id.id, uid=self.manager.id, sudo=True, tz="Pacific/Auckland")
        self.assertEqual(forged._member_portal_projection()["window_count"], 2)
        self.member.write({"company_ids": [Command.set((self.company | self.other_company).ids)]})
        self.assertEqual(forged._member_portal_projection()["window_count"], 2)
        config.set_param("csa_portal.company_id", self.other_company.id)
        result = forged._member_portal_projection()
        self.assertEqual(result["window_count"], 1)
        self.assertEqual(result["items"][0]["reference"], f"/my/csa/memberships/{self.other_owned.id}")

    def test_pagination_count_order_duplicate_dates_and_empty_pages(self):
        self._login()
        extras = self.env["csa.membership"].create([{
            "partner_id": self.member.partner_id.id, "share_plan_id": self.plan.id,
            "start_date": self.today - timedelta(days=30),
        } for _ in range(21)])
        extras._generate_entitlements()
        first = self._get("/my/csa")
        second = self._get("/my/csa/page/2")
        self.assertEqual(len(self._links(first, "membership")), 20)
        self.assertEqual(len(self._links(second, "membership")), 3)
        self.assertFalse(set(self._links(first, "membership")) & set(self._links(second, "membership")))
        projection = self._projection()
        expected = (self.own | self.second | extras).sorted("id", reverse=True)
        self.assertEqual([item["reference"] for item in projection["items"]],
                         [f"/my/csa/memberships/{record.id}" for record in expected[:20]])
        dates = self._projection("entitlements")["items"]
        self.assertEqual([item["distribution_date"] for item in dates], sorted(item["distribution_date"] for item in dates))
        self.assertEqual(self._links(self._get("/my/csa/page/1000"), "membership"), [])
        self.assertIn("window count", first.text)
        for query in ("page=0", "page=-1", "page=1001", "page=1.5", "page=01", "page=1&page=2",
                      "filter=other", "filter=upcoming&filter=history"):
            self._get("/my/csa?" + query, 400)
        self._get("/my/csa/page/2?page=1", 400)
        self.assertEqual(self._projection("entitlements", target_id=self.own.id)["window_count"], 5)

    def test_bounded_window_is_not_retention_or_global_count(self):
        self.assertEqual((projection_module.PAGE_SIZE, projection_module.MAX_PAGE, projection_module.WINDOW), (20, 1000, 20000))
        self._login()
        # Exercise the identical limit+sentinel path at a reduced private test bound;
        # production constants and emitted 20,000 label are asserted separately.
        extras = self.env["csa.membership"].create([{
            "partner_id": self.member.partner_id.id, "share_plan_id": self.plan.id,
            "start_date": self.today,
        } for _ in range(4)])
        with patch.object(projection_module, "WINDOW", 4):
            projection = self._projection()
            self.assertEqual(projection["window_count"], 4)
            self.assertTrue(projection["additional_history"])
            response = self._get("/my/csa")
            self.assertIn("Additional records exist", response.text)
        self.assertTrue(extras.exists())
        self.assertEqual(self._projection()["window_count"], 6)

    def _assert_coherent_window_pages(self, filter, expected, window):
        references = [f"/my/csa/entitlements/{record.id}" for record in expected[:window]]
        with patch.object(projection_module, "WINDOW", window), patch.object(projection_module, "PAGE_SIZE", 1):
            for page in range(1, len(references) + 2):
                wanted = references[page - 1:page]
                for target_id in (None, self.own.id):
                    result = self._projection("entitlements", filter=filter, target_id=target_id, page=page)
                    self.assertEqual(result["window_count"], len(references))
                    self.assertEqual(result["additional_history"], len(expected) > window)
                    self.assertEqual([item["reference"] for item in result["items"]], wanted)
                for url in (f"/my/csa?filter={filter}&page={page}",
                            f"/my/csa/memberships/{self.own.id}?filter={filter}&page={page}"):
                    response = self._get(url)
                    self.assertEqual(self._links(response, "entitlement"), wanted)
                    self.assertEqual("Additional records exist" in response.text, len(expected) > window)

    def test_incoherent_prefix_cannot_hide_valid_window_or_fabricate_sentinel(self):
        self.second.write({"partner_id": self.peer.partner_id.id})
        old = self.own.entitlement_ids
        self._login()
        # Coherent control: same production search, genuinely more than the bound.
        with patch.object(projection_module, "WINDOW", 2):
            control = self._projection("entitlements")
            self.assertEqual(control["window_count"], 2)
            self.assertTrue(control["additional_history"])
        season, _, plan = self._farm(self.company, "SYNTHETIC valid suffix")
        self.env["csa.distribution"].create([{
            "season_id": season.id, "distribution_date": self.today + timedelta(days=offset),
        } for offset in (-23, -22, -21, 60, 61, 62)])
        # Action-stage gate now refuses new cross-season incoherence. Preserve
        # read protection for retained corrupt history via explicit test seam.
        with self.assertRaises(ValidationError):
            self.own.write({"share_plan_id": plan.id})
        self.own._write_authorized({"share_plan_id": plan.id})
        self.own._generate_entitlements()
        valid = self.own.entitlement_ids - old
        self.assertEqual(len(valid), 6)
        service = self.env["csa.entitlement"].with_user(self.member)
        scope = service._member_portal_scope()
        self.assertFalse(any(service._member_entitlement_coherent(record, *scope) for record in old))
        self.assertTrue(all(service._member_entitlement_coherent(record, *scope) for record in valid))
        before = self._snapshot()
        for filter, expected in (
            ("upcoming", valid.filtered(lambda r: r.distribution_date >= self.today).sorted("distribution_date")),
            ("history", valid.filtered(lambda r: r.distribution_date < self.today).sorted("distribution_date", reverse=True)),
        ):
            # Below, exactly at and above the coherent total: only valid rows
            # consume the logical window or prove that another row exists.
            for window in (1, 2, 3, 4):
                self._assert_coherent_window_pages(filter, expected, window)
        for record in old:
            self._get(f"/my/csa/entitlements/{record.id}", 404)
        for record in valid:
            self._get(f"/my/csa/entitlements/{record.id}")
        self.assertEqual(self._snapshot(), before)

    def test_coherent_window_observes_pending_parent_changes_and_empty_control(self):
        _, _, plan = self._farm(self.company, "SYNTHETIC pending parent")
        with patch.object(projection_module, "WINDOW", 2):
            control = self._projection("entitlements")
            self.assertEqual(control["window_count"], 2)
            self.assertTrue(control["additional_history"])
            # No explicit flush/cache invalidation: native field SQL to_flush
            # must see the pending related season recomputation before SELECT.
            (self.own | self.second)._write_authorized({"share_plan_id": plan.id})
            for filter in ("upcoming", "history"):
                result = self._projection("entitlements", filter=filter)
                self.assertEqual(result["window_count"], 0)
                self.assertEqual(result["items"], [])
                self.assertFalse(result["additional_history"])
            self.assertEqual(self._projection("entitlement", target_id=self.entitlement.id)["items"], [])
            (self.own | self.second)._write_authorized({"share_plan_id": self.plan.id})
            restored = self._projection("entitlements")
            self.assertEqual(restored["window_count"], 2)
            self.assertTrue(restored["additional_history"])

    def test_public_token_only_and_staff_not_member_adapter(self):
        self.authenticate(None, None)
        for url in ("/my/csa", f"/my/csa/memberships/{self.own.id}",
                    f"/my/csa/entitlements/{self.entitlement.id}?access_token=guess"):
            response = self.url_open(url, allow_redirects=False)
            self.assertIn(response.status_code, (302, 303))
            self.assertIn("/web/login", response.headers["Location"])
            self.assertNotIn("Own effective site", response.text)
        self._login(self.manager)
        self._get("/my/csa", 404)
        self._get(f"/my/csa/memberships/{self.own.id}", 404)

    def test_generic_crud_rpc_image_export_and_related_denied(self):
        for group in ("base.group_user", "csa_core.group_csa_user", "csa_core.group_csa_manager", "stock.group_stock_user"):
            self.assertFalse(self.member.has_group(group))
        models = [name for name in self.env.registry if name.startswith("csa.")]
        for name in models:
            model = self.env[name].with_user(self.member)
            with self.assertRaises(AccessError), self.cr.savepoint():
                model.search([])
        owned = self.own.with_user(self.member)
        with self.assertRaises(UserError), self.cr.savepoint():
            owned.export_data(["partner_id/name"])
        for operation in (lambda: owned.read(["partner_id"]),
                          lambda: owned.read_group([], ["id"], []), lambda: owned.write({"start_date": self.today}),
                          lambda: owned.unlink(), lambda: owned.create({"partner_id": self.member.partner_id.id, "share_plan_id": self.plan.id})):
            with self.assertRaises(AccessError), self.cr.savepoint():
                operation()
        self._login()
        for method, args in (("search_read", [[]]), ("read", [[self.own.id], ["partner_id"]]),
                             ("_member_portal_projection", [])):
            model = "csa.entitlement" if method.startswith("_") else "csa.membership"
            result = self.url_open(f"/web/dataset/call_kw/{model}/{method}", method="POST", json={
                "jsonrpc": "2.0", "method": "call", "params": {"model": model, "method": method,
                "args": args, "kwargs": {}}, "id": 1,
            }).json()
            self.assertIn("error", result)
            self.assertNotIn("Own effective site", json.dumps(result))
        image = self.url_open(f"/web/image/csa.membership/{self.own.id}/partner_id", allow_redirects=False)
        missing = self.url_open("/web/image/csa.membership/2147483647/partner_id", allow_redirects=False)
        self.assertEqual((image.status_code, image.content), (missing.status_code, missing.content))

    def test_repeated_get_head_options_and_wrong_methods_no_business_delta(self):
        self._login()
        self.env.flush_all()
        before = self._snapshot()
        urls = ["/my/csa", "/my/csa?filter=history", f"/my/csa/memberships/{self.own.id}",
                f"/my/csa/entitlements/{self.entitlement.id}"]
        for url in urls:
            self._get(url)
            self._get(url)
            self._get(url, method="HEAD")
            self.url_open(url, method="OPTIONS", allow_redirects=False)
            response = self.url_open(url, method="POST", data={}, allow_redirects=False)
            self.assertIn(response.status_code, (400, 405))
        self.url_open(f"/my/csa/entitlements/{self.entitlement.id}/disposition", method="POST", data={}, allow_redirects=False)
        self._wait_remaining_requests()
        self.env.invalidate_all()
        self.assertEqual(self._snapshot(), before)

    def test_cancelled_completed_and_disposition_history_truthful(self):
        past = self.own.entitlement_ids.filtered(lambda r: r.distribution_date < self.today).sorted("id")
        past[0].with_user(self.manager).action_accept_skip("other", "PRIVATE operator note")
        past[1].with_user(self.manager).action_accept_donation_intent("member_request")
        self.distributions.filtered(lambda r: r.distribution_date == self.today + timedelta(days=7)).with_user(self.manager).action_cancel()
        self.second.with_user(self.manager).action_cancel()
        # No baseline completion service exists for memberships. This fixture uses
        # the private lifecycle seam only to exercise a retained completed value.
        completed = self._membership(self.member.partner_id, self.plan)
        completed._write_authorized({"state": "completed"})
        self._login()
        history = self._get("/my/csa?filter=history")
        self.assertIn("Donation intent (not physical donation or delivery)", history.text)
        self.assertIn("Skipped", history.text)
        self.assertIn("read-only history, not an active pickup", history.text)
        self.assertNotIn("PRIVATE operator note", history.text)
        for membership in (completed, self.second):
            detail = self._get(f"/my/csa/memberships/{membership.id}?filter=history")
            self.assertIn(membership.state, detail.text)
            self.assertEqual(self._projection("entitlements", target_id=membership.id)["window_count"], 0)
        entry = self._get(f"/my/csa/entitlements/{past[1].id}")
        self.assertIn("not an active pickup", entry.text)

    def test_owner_change_revoked_login_and_user_switch_reauthorize(self):
        self._login()
        self._get(f"/my/csa/memberships/{self.own.id}")
        self.own.write({"partner_id": self.peer.partner_id.id})
        self._get(f"/my/csa/memberships/{self.own.id}", 404)
        self._get(f"/my/csa/entitlements/{self.entitlement.id}", 404)
        self._login(self.peer)
        self._get(f"/my/csa/memberships/{self.own.id}")
        self._get(f"/my/csa/memberships/{self.second.id}", 404)
        self._login()
        self.member.write({"active": False})
        response = self.url_open("/my/csa", allow_redirects=False)
        self.assertIn(response.status_code, (302, 303, 404))
        self.assertNotIn("Own effective site", response.text)

    def test_incoherent_parents_fail_closed_without_relation_leaks(self):
        other_season, _, other_plan = self._farm(self.company, "PRIVATE retargeted season")
        with self.assertRaises(ValidationError):
            self.own.write({"share_plan_id": other_plan.id})
        self.own._write_authorized({"share_plan_id": other_plan.id})
        self._login()
        self._get(f"/my/csa/entitlements/{self.entitlement.id}", 404)
        commitments = self._projection("entitlements")
        self.assertNotIn(f"/my/csa/entitlements/{self.entitlement.id}", [item["reference"] for item in commitments["items"]])
        self.assertEqual(other_season, self.own.season_id)

    def test_hostile_text_http_escaping_and_home_navigation_cache(self):
        self._login()
        home = self._get("/my/home")
        self.assertIn('href="/my/csa"', home.text)
        response = self._get(f"/my/csa/entitlements/{self.entitlement.id}")
        document = html.fromstring(response.content)
        self.assertIn(HOSTILE, document.xpath("//*[@id='csa-content']")[0].text_content())
        self.assertEqual(document.xpath("//*[@id='csa-content']//img | //*[@id='csa-content']//script"), [])
        self.assertNotIn('<img src=x', response.text)

    def test_native_handoff_and_missed_outcomes_read_without_stock_effect(self):
        # Real authorized allocation/reservation/custody/handoff, no fabricated
        # delivered state. All fixtures roll back with HttpCase, never commit.
        distribution = self.distributions.filtered(lambda r: r.distribution_date == self.today)
        distribution.with_user(self.manager).action_lock_members()
        product = self.env["product.template"].create({
            "name": "SYNTHETIC portal produce", "is_storable": True, "tracking": "lot",
            "uom_id": self.env.ref("uom.product_uom_kgm").id,
        }).product_variant_id
        lot = self.env["stock.lot"].create({"name": "PRIVATE lot", "product_id": product.id, "company_id": self.company.id})
        source = self.env["stock.warehouse"].search([("company_id", "=", self.company.id)], limit=1).lot_stock_id
        self.env["stock.quant"]._update_available_quantity(product, source, 100, lot_id=lot)
        allocation = self.env["csa.allocation"].create({"distribution_id": distribution.id})
        availability = self.env["csa.harvest.availability.line"].create({
            "allocation_id": allocation.id, "product_id": product.id, "lot_id": lot.id,
            "quantity": 100, "product_uom_id": product.uom_id.id,
        })
        self.env["csa.allocation.line"].create({
            "allocation_id": allocation.id, "availability_line_id": availability.id, "share_plan_id": self.plan.id,
            "quantity": 1, "product_uom_id": product.uom_id.id,
        })
        allocation.with_user(self.manager).action_propose()
        allocation.with_user(self.manager).action_approve()
        allocation.with_user(self.manager).action_generate_stock_fulfillment()
        fulfillments = self.env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)])
        for record in fulfillments.with_user(self.manager):
            record.action_record_packed()
            record.action_record_dispatched()
            record.action_record_site_received()
        own = fulfillments.filtered(lambda r: r.entitlement_id == self.entitlement).with_user(self.manager)
        own.action_record_missed()
        self._login()
        before = self._snapshot()
        missed = self._get(f"/my/csa/entitlements/{self.entitlement.id}")
        self.assertIn("Missed pickup", missed.text)
        self.assertIn(f"/my/csa/entitlements/{self.entitlement.id}",
                      self._links(self._get("/my/csa?filter=history"), "entitlement"))
        self.assertNotIn("PRIVATE lot", missed.text)
        self.assertEqual(self._snapshot(), before)
        own.action_correct_missed("member_present")
        own.action_record_member_handoff()
        self.assertEqual(own.picking_id.state, "done")
        before = self._snapshot()
        delivered = self._get(f"/my/csa/entitlements/{self.entitlement.id}")
        self.assertIn("Delivered", delivered.text)
        self.assertIn("not an active pickup", delivered.text)
        self.assertEqual(self._snapshot(), before)

    def test_browser_nonadmin_navigation_hostile_dom_and_no_actions(self):
        self.browser_js("/my/home", f"""
            (async () => {{
                const ensure = (test, message) => {{ if (!test) throw new Error(message); }};
                const homeLink = document.querySelector('a[href="/my/csa"]');
                ensure(homeLink, 'native home entry absent');
                const response = await fetch(homeLink.href);
                ensure(response.headers.get('Cache-Control') === 'private, no-store', 'unsafe cache');
                const frame = document.createElement('iframe');
                document.body.append(frame);
                const navigate = (action) => new Promise((resolve, reject) => {{
                    const timer = setTimeout(() => reject(new Error('navigation timeout')), 20000);
                    frame.onload = () => {{ clearTimeout(timer); resolve(frame.contentDocument); }};
                    action();
                }});
                let doc = await navigate(() => frame.src = homeLink.href);
                const own = doc.querySelector('a[href="/my/csa/memberships/{self.own.id}"]');
                ensure(own, 'owned membership absent');
                ensure(!doc.querySelector('a[href="/my/csa/memberships/{self.foreign.id}"]'), 'peer link');
                doc = await navigate(() => own.click());
                ensure(doc.querySelector('.csa-membership-fields'), 'membership navigation');
                const dated = doc.querySelector('a[href="/my/csa/entitlements/{self.entitlement.id}"]');
                ensure(dated, 'generated dated link');
                doc = await navigate(() => dated.click());
                const content = doc.querySelector('#csa-content');
                ensure(content.textContent.includes({json.dumps(HOSTILE)}), 'hostile text lost');
                ensure(!content.querySelector('script,img,[onerror]') && !frame.contentWindow.csaInjected, 'hostile text executed');
                ensure(!content.querySelector('form,button,input') && !content.textContent.includes('PRIVATE'), 'write control or private data');
                doc = await navigate(() => frame.src = '/my/csa');
                const historyLink = doc.querySelector('#csa-history');
                ensure(historyLink, 'history navigation absent');
                doc = await navigate(() => historyLink.click());
                ensure(doc.querySelector('#csa-calendar').textContent.includes('Distribution history'), 'history missing');
                ensure(doc.querySelectorAll('.csa-entitlement-row').length === 4, 'history count');
                doc = await navigate(() => frame.contentWindow.location.reload());
                ensure(!doc.querySelector('a[href="/my/csa/memberships/{self.foreign.id}"]'), 'peer after reload');
                doc = await navigate(() => frame.contentWindow.history.back());
                ensure(doc.querySelector('#csa-calendar').textContent.includes('Upcoming generated calendar'), 'back navigation');
                ensure(!doc.querySelector('a[href="/my/csa/memberships/{self.foreign.id}"]'), 'peer after back');
                const foreign = await fetch('/my/csa/entitlements/{self.peer_entitlement.id}');
                ensure(foreign.status === 404 && foreign.headers.get('Cache-Control') === 'private, no-store', 'foreign disclosure/cache');
                console.log('CSA_READONLY_BROWSER_OK');
            }})().catch(error => console.error(error));
        """, login=self.member.login, ready="!!document.querySelector('.o_portal_my_home')", success_signal="CSA_READONLY_BROWSER_OK")

    def test_browser_peer_session_has_no_prior_owner_data(self):
        self.browser_js("/my/csa", f"""
            (async () => {{
                const ensure = (test, message) => {{ if (!test) throw new Error(message); }};
                const content = document.querySelector('#csa-content');
                ensure(content.querySelector('a[href="/my/csa/memberships/{self.foreign.id}"]'), 'peer own record missing');
                ensure(!content.querySelector('a[href="/my/csa/memberships/{self.own.id}"]'), 'prior owner record');
                const response = await fetch('/my/csa/entitlements/{self.entitlement.id}');
                ensure(response.status === 404 && response.headers.get('Cache-Control') === 'private, no-store', 'prior owner detail/cache');
                ensure(!(await response.text()).includes('Own effective site'), 'prior owner text');
                console.log('CSA_PEER_BROWSER_OK');
            }})().catch(error => console.error(error));
        """, login=self.peer.login, ready="!!document.querySelector('#csa-content')", success_signal="CSA_PEER_BROWSER_OK")
