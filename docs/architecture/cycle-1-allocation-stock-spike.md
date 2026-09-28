# Cycle 1 allocation and stock spike evidence

## Model and dependency diagram

```mermaid
graph LR
  DIST[csa.distribution] --> ALLOC[csa.allocation]
  ALLOC --> AVAIL[csa.harvest.availability.line]
  ALLOC --> OUT[csa.allocation.line per share plan]
  OUT --> ENT[csa.entitlement]
  AVAIL --> LOT[stock.lot]
  ENT --> PICK[stock.picking per entitlement]
  OUT --> MOVE[stock.move and stock.move.line]
  LOT --> MOVE
  PICK --> BATCH[stock.picking.batch per drop site]
  PICK --> ROSTER[csa.dispatch.roster.line]
```

`csa_allocation` depends on core, distribution, and product. `csa_stock` depends on allocation, stock, and the native `stock_picking_batch` add-on. No MRP, payment, portal, Dispatch Management, SNAP, or routing optimizer is required.

## Odoo mapping and operational fit

| CSA concern | CSA record | Native Odoo execution |
| --- | --- | --- |
| availability | availability line + named lot | product/UoM + `stock.lot` |
| approved per-share output | allocation line | stock demand calculation |
| member fulfillment | entitlement fulfillment | outgoing `stock.picking` and `stock.move` |
| affected-customer recall | fulfillment picking move lines | lot-bearing `stock.move.line` -> picking partner |
| drop-site loading | allocation/site batch | `stock.picking.batch`, including native print action |
| roster | generated minimal roster line | no generic native data exposure |

The batch report is usable as a loading summary. Individual packages are not generated: use native `stock.package` only after a packing station proves that box-level package scanning is needed. Drop sites do not become locations in this spike; doing so would require proving the internal-transfer custody model. Native batch transfers are installed Community functionality; Dispatch Management availability, route sequence, route capacity, and printable dispatch artifacts remain an Enterprise/install-state investigation.

## Automated spike result

The focused 3-member/2-site test uses Carrot Lot A and Tomato Lot B. Plan A has two eligible entitlements; Plan B has one. Allocation outputs create 5 kg carrot demand and 2 kg tomato demand. Two native batches and three entitlement pickings are created. A repeat generation action creates no duplicates. Carrot recall returns exactly all three members; Tomato recall returns exactly the two Plan A members.

## Evidence limits and unknowns

This proves lot-to-picking-partner recall only for lots selected at allocation time and retained on native move lines. It does not prove field, harvest-event, wash/pack, worker, package, handoff signature, or final physical possession provenance. It also does not reserve stock or validate availability against on-hand inventory; availability is a manager-entered operational assertion. Cycle 2 adds the reservation and custody boundary in ADR 0004 without rewriting this historical result.

## Backlog and next-cycle recommendation

1. Add an assigned-site dispatch role with explicit site/date record rules before giving non-manager staff a roster.
2. Prove package scanning and a farm-to-drop-site internal location strategy.
3. Investigate installed Dispatch Management/Enterprise capability and route constraints before modeling sequences.
4. Add stock reservation, shortage handling, and fulfillment completion/reconciliation.
5. Keep portal, assistance, SNAP, and payment work out of this lane.
