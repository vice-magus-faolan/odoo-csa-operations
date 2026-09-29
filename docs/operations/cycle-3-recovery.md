# Cycle 3 operator recovery

## Safe recovery boundaries

Cycle 3 records operational evidence; it does not create a stock remedy workflow.

- Retry an identical skip, donation intent, disposition reversal, missed observation, or missed correction with the same reason payload. The service returns the existing immutable event.
- A different retry payload for the same server-derived operation key fails. Do not edit, delete, or overwrite evidence to retry.
- Reverse a pre-lock skip or donation intent only through the linked reversal before member lock and before a fulfillment exists.
- Correct a missed-pickup observation only while its native picking is open, the distribution is in progress, and the reservation remains full. The correction restores only CSA custody to `site_received`; it does not move stock or declare delivery.
- Record delivery only through the existing authorized member-handoff service. It validates the native outgoing picking and creates delivery evidence in one transaction.
- If a picking is already done or cancelled outside the CSA handoff path, or stock/delivery is disputed, preserve the evidence and leave the fulfillment unreconciled for a later, separately approved native remedy workflow.

Do not use generic create/write, context defaults, direct SQL, history deletion, reset-to-draft, or destructive cleanup as recovery.

## Loading and roster

The loading-batch summary is a read-only projection of CSA fulfillments, shortages, entitlement dispositions, and native batch linkage. It contains no member identity. Use the native Batch Transfer report for product/move detail.

The Pickup Roster is manager-only and contains only the distribution date, site, existing picking reference, member display name, share plan, and current outcome. Printing or viewing either surface does not change custody, reservation, delivery, or reconciliation state.
