# Cycle 2 operator recovery notes

1. For partial or zero reservation before dispatch, replenish in Odoo Inventory
   and run the authorized CSA reservation retry. It re-observes the same
   fulfillment and shortage records; do not regenerate allocation fulfillment.
2. To hand a share to a member, record packed, dispatched, and site-received
   custody in order, then use the authorized handoff action. It validates the
   full native picking and records delivery atomically.
3. If a native picking was validated or cancelled outside CSA actions, run the
   authorized native-outcome reconciliation action. It records the discrepancy
   and prevents closeout until the resulting state is reconciled.
4. Reconcile every site batch only after each fulfillment has a terminal
   delivery or pre-dispatch cancellation pair. Then complete the distribution.
5. Never directly edit CSA custody, reservation, shortage, batch, roster, or
   entitlement lifecycle fields. They are evidence-bearing projections. For a
   done-picking correction, retain the evidence and escalate to a separately
   approved Odoo return/remedy workflow.
