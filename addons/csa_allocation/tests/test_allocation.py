from datetime import date

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged("post_install", "-at_install")
class TestCsaAllocation(TransactionCase):
    def setUp(self):
        super().setUp()
        self.company = self.env.company
        self.season = self.env["csa.season"].create({
            "name": "Allocation Season",
            "company_id": self.company.id,
            "date_start": date.today(),
            "date_end": date.today(),
        })
        self.site = self.env["csa.drop.site"].create({
            "name": "Allocation Site", "company_id": self.company.id,
        })
        self.plan = self.env["csa.share.plan"].create({
            "name": "Full Share",
            "season_id": self.season.id,
            "default_drop_site_id": self.site.id,
        })
        self.distribution = self.env["csa.distribution"].create({
            "season_id": self.season.id, "distribution_date": date.today(),
        })
        self.distribution.action_open()
        self.product_uom = self.env.ref("uom.product_uom_kgm")
        self.product = self.env["product.template"].create({
            "name": "Carrots",
            "uom_id": self.product_uom.id,
        }).product_variant_id
        # Keep allocation-only installs valid; stock extends availability with a lot.
        self.availability_extra = {}
        if "lot_id" in self.env["csa.harvest.availability.line"]._fields:
            lot = self.env["stock.lot"].create({
                "name": "Allocation fixture lot", "product_id": self.product.id,
                "company_id": self.company.id,
            })
            self.availability_extra["lot_id"] = lot.id
        for index in range(3):
            membership = self.env["csa.membership"].create({
                "partner_id": self.env["res.partner"].create({
                    "name": f"Member {index}",
                }).id,
                "share_plan_id": self.plan.id,
            })
            membership._generate_entitlements()
        self.distribution.action_lock_members()
        manager_group = self.env.ref("csa_core.group_csa_manager")
        internal_group = self.env.ref("base.group_user")
        self.manager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Allocation Manager",
            "login": "allocation-manager",
            "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [internal_group.id, manager_group.id])],
        })

    def _as_manager(self, recordset):
        return recordset.with_user(self.manager).with_context(allowed_company_ids=[self.company.id])

    def test_approved_allocation_records_per_share_demand_and_locks_lines(self):
        allocation = self.env["csa.allocation"].create({
            "distribution_id": self.distribution.id,
        })
        availability = self.env["csa.harvest.availability.line"].create({
            "allocation_id": allocation.id,
            "product_id": self.product.id,
            "quantity": 6,
            **self.availability_extra,
            "product_uom_id": self.product_uom.id,
        })
        line = self.env["csa.allocation.line"].create({
            "allocation_id": allocation.id,
            "availability_line_id": availability.id,
            "share_plan_id": self.plan.id,
            "quantity": 2,
            "product_uom_id": self.product_uom.id,
        })

        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()

        self.assertEqual(allocation.state, "approved")
        self.assertEqual(line.demand_quantity, 6)
        with self.assertRaises(ValidationError):
            line.write({"quantity": 1})

    def test_approval_rejects_demand_that_exceeds_available_lot_quantity(self):
        allocation = self.env["csa.allocation"].create({
            "distribution_id": self.distribution.id,
        })
        availability = self.env["csa.harvest.availability.line"].create({
            "allocation_id": allocation.id,
            "product_id": self.product.id,
            "quantity": 5,
            **self.availability_extra,
            "product_uom_id": self.product_uom.id,
        })
        self.env["csa.allocation.line"].create({
            "allocation_id": allocation.id,
            "availability_line_id": availability.id,
            "share_plan_id": self.plan.id,
            "quantity": 2,
            "product_uom_id": self.product_uom.id,
        })

        self._as_manager(allocation).action_propose()
        with self.assertRaises(ValidationError):
            self._as_manager(allocation).action_approve()

    def test_manager_create_paths_lock_availability_and_output_after_approval(self):
        allocation = self.env["csa.allocation"].create({
            "distribution_id": self.distribution.id,
        })
        manager_availability = self._as_manager(self.env["csa.harvest.availability.line"])
        manager_output = self._as_manager(self.env["csa.allocation.line"])
        availability = manager_availability.create({
            **self.availability_extra,
            "allocation_id": allocation.id,
            "product_id": self.product.id,
            "quantity": 6,
            "product_uom_id": self.product_uom.id,
        })
        unused_availability = manager_availability.create({
            **self.availability_extra,
            "allocation_id": allocation.id,
            "product_id": self.product.id,
            "quantity": 1,
            "product_uom_id": self.product_uom.id,
        })
        manager_output.create({
            "allocation_id": allocation.id,
            "availability_line_id": availability.id,
            "share_plan_id": self.plan.id,
            "quantity": 2,
            "product_uom_id": self.product_uom.id,
        })

        self._as_manager(allocation).action_propose()
        self._as_manager(allocation).action_approve()

        with self.assertRaises(ValidationError):
            manager_availability.create({
                "allocation_id": allocation.id,
                "product_id": self.product.id,
                "quantity": 1,
                "product_uom_id": self.product_uom.id,
            })
        with self.assertRaises(ValidationError):
            manager_availability.with_context(default_allocation_id=allocation.id).create([
                {"product_id": self.product.id, "quantity": 1, "product_uom_id": self.product_uom.id},
                {"product_id": self.product.id, "quantity": 1, "product_uom_id": self.product_uom.id},
            ])
        with self.assertRaises(ValidationError):
            manager_output.create({
                "allocation_id": allocation.id,
                "availability_line_id": unused_availability.id,
                "share_plan_id": self.plan.id,
                "quantity": 1,
                "product_uom_id": self.product_uom.id,
            })
        with self.assertRaises(ValidationError):
            manager_output.with_context(default_allocation_id=allocation.id).create([
                {
                    "availability_line_id": unused_availability.id,
                    "share_plan_id": self.plan.id,
                    "quantity": 1,
                    "product_uom_id": self.product_uom.id,
                },
                {
                    "availability_line_id": unused_availability.id,
                    "share_plan_id": self.plan.id,
                    "quantity": 1,
                    "product_uom_id": self.product_uom.id,
                },
            ])
        with self.assertRaises(ValidationError):
            self._as_manager(allocation).write({
                "availability_line_ids": [(0, 0, {
                    "product_id": self.product.id,
                    "quantity": 1,
                    "product_uom_id": self.product_uom.id,
                })],
            })
        with self.assertRaises(ValidationError):
            self._as_manager(allocation).write({
                "line_ids": [(0, 0, {
                    "availability_line_id": unused_availability.id,
                    "share_plan_id": self.plan.id,
                    "quantity": 1,
                    "product_uom_id": self.product_uom.id,
                })],
            })
