"""Synthetic, test-owned persisted upgrade fixture. Never load on customer DBs.

Run by the isolated verifier through Odoo shell. The only commit is fixture setup,
owned by this harness, not a business model or an Odoo TransactionCase.
"""
import hashlib
import json
import os
from datetime import date, timedelta


NATIVE_FIELDS = {
    "stock.picking": ["name", "state", "partner_id", "picking_type_id", "move_ids", "batch_id"],
    "stock.move": ["picking_id", "product_id", "product_uom_qty", "product_uom", "state", "move_line_ids", "quantity"],
    "stock.move.line": ["move_id", "picking_id", "product_id", "quantity", "lot_id", "location_id", "location_dest_id"],
    "stock.lot": ["name", "product_id", "company_id"],
    "stock.quant": ["product_id", "location_id", "lot_id", "quantity", "reserved_quantity"],
    "stock.picking.batch": ["name", "picking_ids", "state", "company_id"],
    "sale.order": ["name", "state", "partner_id", "order_line"],
    "sale.order.line": ["order_id", "product_id", "product_uom_qty", "price_unit", "state"],
}


def emit(value):
    print("CSA_FIXTURE_JSON=" + json.dumps(value, sort_keys=True, default=str))


def domain_records(env, name):
    return env[name].with_context(active_test=False).search([], order="id")


def snapshot_rows(env, name, fields):
    """Canonicalize relation membership, not PostgreSQL's incidental row order.

    An x2many read carries IDs, not a persisted ordering contract. Keep every ID
    and all stored field values; ordered business data remains in stored fields.
    Many2one pairs and ordinary array/scalar fields must not be reordered.
    """
    rows = domain_records(env, name).read(fields)
    relations = [key for key in fields if env[name]._fields[key].type in {"one2many", "many2many"}]
    for row in rows:
        for key in relations:
            row[key] = sorted(row[key])
    return rows


def snapshot(env, field_contract=None):
    models = sorted(name for name in env.registry if name.startswith("csa.") and not env[name]._transient)
    contracts = field_contract or {}
    if field_contract is None:
        for name in models:
            contracts[name] = sorted(
                key for key, field in env[name]._fields.items()
                if field.store and key not in {"create_date", "write_date", "write_uid", "create_uid", "display_name"}
            )
        contracts.update(NATIVE_FIELDS)
    data = {name: snapshot_rows(env, name, fields) for name, fields in contracts.items()}
    encoded = json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))
    # ORM relational reads use tuples/date objects; emitted JSON uses lists/strings.
    # Compare the identical canonical representation, without dropping any fields.
    return {"fields": contracts, "data": json.loads(encoded), "sha256": hashlib.sha256(encoded.encode()).hexdigest()}


def stock_fixture(env, distribution, plan, product, lot, manager, quantity, mode):
    """Use baseline public allocation/stock services, preserving native truth."""
    distribution.with_user(manager).action_lock_members()
    allocation = env["csa.allocation"].create({"distribution_id": distribution.id})
    uom = product.uom_id
    availability = env["csa.harvest.availability.line"].create({
        "allocation_id": allocation.id, "product_id": product.id, "lot_id": lot.id,
        "quantity": 100, "product_uom_id": uom.id,
    })
    env["csa.allocation.line"].create({
        "allocation_id": allocation.id, "availability_line_id": availability.id,
        "share_plan_id": plan.id, "quantity": 1, "product_uom_id": uom.id,
    })
    source = env["stock.warehouse"].search([("company_id", "=", env.company.id)], limit=1).lot_stock_id
    env["stock.quant"]._update_available_quantity(product, source, quantity, lot_id=lot)
    allocation.with_user(manager).action_propose()
    allocation.with_user(manager).action_approve()
    allocation.with_user(manager).action_generate_stock_fulfillment()
    fulfillments = env["csa.stock.fulfillment"].search([("allocation_id", "=", allocation.id)])
    if mode == "completed":
        for record in fulfillments:
            scoped = record.with_user(manager)
            scoped.action_record_packed()
            scoped.action_record_dispatched()
            scoped.action_record_site_received()
        first = fulfillments[:1].with_user(manager)
        first.action_record_missed()
        first.action_correct_missed("member_present")
        for record in fulfillments:
            record.with_user(manager).action_record_member_handoff()
        env["csa.drop.site.batch"].search([("allocation_id", "=", allocation.id)]).with_user(manager).action_reconcile()
        distribution.with_user(manager).action_complete()
    elif mode == "external_done":
        first = fulfillments[:1]
        assert first.picking_id.button_validate() is True
        first.with_user(manager).action_reconcile_native_outcome()
        assert first.custody_state == "needs_reconciliation"
    else:
        assert {record.reservation_state for record in fulfillments} == {"partial", "zero"}
    return fulfillments


def create_fixture(env):
    assert not env["csa.season"].search_count([]), "Fixture setup requires a new baseline database"
    company = env.company
    manager = env["res.users"].with_context(no_reset_password=True).create({
        "name": "Synthetic Migration Manager", "login": "csa-migration-manager",
        "company_id": company.id, "company_ids": [(6, 0, company.ids)],
        "group_ids": [(6, 0, [env.ref(name).id for name in (
            "base.group_user", "csa_core.group_csa_manager", "stock.group_stock_user",
        )])],
    })
    today = date.today()
    season = env["csa.season"].create({
        "name": "SYNTHETIC baseline migration", "date_start": today,
        "date_end": today + timedelta(days=42), "state": "active",
    })
    site = env["csa.drop.site"].create({"name": "SYNTHETIC fixture site"})
    plan = env["csa.share.plan"].create({
        "name": "Synthetic plan", "season_id": season.id, "default_drop_site_id": site.id,
    })
    dates = env["csa.distribution"]
    for offset in range(6):
        dates |= env["csa.distribution"].create({
            "season_id": season.id, "distribution_date": today + timedelta(days=offset * 7),
        })
    dates.with_user(manager).action_open()
    share = env["product.template"].create({"name": "Synthetic enrollment", "company_id": company.id, "csa_share_plan_id": plan.id})
    members = env["csa.membership"]
    for index in range(3):
        partner = env["res.partner"].create({"name": f"SYNTHETIC member {index}"})
        order = env["sale.order"].create({"partner_id": partner.id})
        env["sale.order.line"].create({
            "order_id": order.id, "product_id": share.product_variant_id.id,
            "product_uom_qty": 1, "price_unit": 0,
        })
        order.action_confirm()
        members |= env["csa.membership"].search([("source_sale_line_id", "in", order.order_line.ids)])
    assert len(members) == 3
    entitlements = env["csa.entitlement"].search([("distribution_id", "=", dates[0].id)], order="id")
    entitlements[0].with_user(manager).action_accept_skip("member_request")
    entitlements[1].with_user(manager).action_accept_donation_intent("member_request")
    entitlements[2].with_user(manager).action_accept_skip("farm_decision")
    entitlements[2].with_user(manager).action_reverse_disposition("request_withdrawn")
    dates[1].with_user(manager).action_cancel()
    for distribution, quantity, mode in zip(dates[2:5], (3, 0.5, 3), ("completed", "shortage", "external_done")):
        product = env["product.template"].create({
            "name": f"Synthetic produce {mode}", "uom_id": env.ref("uom.product_uom_kgm").id,
            "is_storable": True, "tracking": "lot",
        }).product_variant_id
        lot = env["stock.lot"].create({"name": f"Synthetic lot {mode}", "product_id": product.id, "company_id": company.id})
        stock_fixture(env, distribution, plan, product, lot, manager, quantity, mode)
    # Cancel a separate membership whose dates have no fulfillment, through the
    # native domain action. Do not fabricate a completed membership state.
    other_season = env["csa.season"].create({
        "name": "Synthetic cancellation", "date_start": today, "date_end": today,
    })
    other_plan = env["csa.share.plan"].create({
        "name": "Synthetic cancellation plan", "season_id": other_season.id,
        "default_drop_site_id": site.id,
    })
    cancelled = env["csa.membership"].create({"partner_id": members[0].partner_id.id, "share_plan_id": other_plan.id})
    cancelled.with_user(manager).action_cancel()
    env.flush_all()
    result = snapshot(env)
    env.cr.commit()  # Explicitly owned synthetic fixture transaction, never business code.
    emit(result)


def compare_fixture(env):
    baseline = json.loads(os.environ["CSA_BASELINE_SNAPSHOT"])
    current = snapshot(env, baseline["fields"])
    assert current == baseline, "Baseline business/native record identity or evidence changed"
    if "csa.member.action.policy" in env.registry:
        assert not env["csa.member.action.policy"].search_count([])
        assert not env["csa.member.request.receipt"].search_count([])
        assert not env["csa.season"].search([]).filtered("member_business_tz")
        assert not env["csa.distribution"].search([]).filtered("member_policy_id")
    env["csa.membership"].search([("state", "=", "active")])._generate_entitlements()
    assert snapshot(env, baseline["fields"]) == baseline, "Generation retry changed retained evidence"
    emit({"preserved": True, "baseline_sha256": baseline["sha256"],
          "candidate_sha256": current["sha256"], "models": len(current["data"]),
          "records": sum(len(rows) for rows in current["data"].values())})


shell_env = globals().get("env")  # Odoo shell injection; imports permit offline guards.
if shell_env is not None:
    if os.environ["CSA_FIXTURE_PHASE"] == "create":
        create_fixture(shell_env)
    else:
        compare_fixture(shell_env)
