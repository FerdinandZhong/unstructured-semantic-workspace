# Foundation review: manufacturing (27 November 2026)

For the user's review. The foundation is the semantic model plus the ontology and its model mapping. By the user's decision of 27 November it is a given, approved input of the Semantic Workspace, like the semantic model. This application does not approve it.

Files under review, in this folder: `manufacturing_ontology.yaml`, `manufacturing_model.mapping.yaml`. Data is synthetic (Microsoft AdventureWorks sample).

## 1. What the ontology holds today

14 entity types, 26 value types, 4 rules. It maps 62 of the 231 fields of the semantic model.

| Entity | Identified by | Relationships |
|---|---|---|
| Product | number | number, name, colour, list price, standard cost, days to manufacture, model, category |
| ProductModel | number | name |
| Customer | number | account number, store |
| ResellerStore | number | name |
| Vendor | number | account number, name, credit rating |
| VendorProduct | vendor and product | average lead time, standard price, minimum order quantity |
| SalesOrder | number | order number (text), customer, order date, year, due date, ship date, subtotal, total due, customer's purchase order reference, channel |
| SalesOrderLine | number | order, product, quantity, unit price, discount, line total |
| PurchaseOrder | number | vendor, order date, year, total due |
| PurchaseOrderLine | number | order, product, quantity, unit price, line total, due date, received, rejected and stocked quantity |
| WorkOrder | number | product, requested quantity, scrapped quantity, start date, end date |
| Contract (document) | document id | contract number, customer, vendor, order covered, contract amended, signing date, effective date, total amount, warranty period, inspection period, payment term |
| ContractLine (document) | contract and line number | product, quantity, unit price, line amount, delivery deadline, minimum annual quantity, lead time |
| LateSalesOrder (derived) | — | a sales order whose ship date is after its due date |

Rules today: late sales order; sales line total = unit price × (1 − discount) × quantity; purchase line total = quantity × unit price; stocked quantity = received − rejected.

## 2. Gaps that matter for linking documents

These are the fields the held-out forms and amendments state, and the ontology does not yet cover. Each proposed item maps to an existing field of the semantic model; the model is not changed.

| # | Proposed addition | Maps to | Why |
|---|---|---|---|
| 1 | SalesOrder: `tax`, `freight` | `Sales_SalesOrderHeader.TaxAmt`, `.Freight` | Order forms state all four amounts |
| 2 | Rule: SalesOrder total due = subtotal + tax + freight | — | Separates subtotal from total due; lets code check a stated amount |
| 3 | PurchaseOrder: `subtotal`, `tax`, `freight`, `ship_date`, `ship_method` | `Purchasing_PurchaseOrderHeader.SubTotal`, `.TaxAmt`, `.Freight`, `.ShipDate`, `.ShipMethodID` | The purchasing form linked 6 of 34 fields on the held-out set |
| 4 | Rule: PurchaseOrder total due = subtotal + tax + freight | — | As item 2 |
| 5 | New entity ShipMethod: `name` | `Purchasing_ShipMethod.Name` | Stated on purchase forms |
| 6 | SalesOrder: `ship_method`, `account_number` | `Sales_SalesOrderHeader.ShipMethodID`, `.AccountNumber` | Stated on sales forms |
| 7 | New entity WorkOrderStep, identified by work order, product and sequence: location, scheduled and actual start and end date, actual hours, planned cost, actual cost | `Production_WorkOrderRouting.*` | Work order forms; none of its 12 fields is covered |
| 8 | New entity WorkCentre (location): `name` | `Production_Location.Name` | Named on work order forms |
| 9 | WorkOrder: `stocked_quantity`, `due_date`, `scrap_reason` | `Production_WorkOrder.StockedQty`, `.DueDate`, `.ScrapReasonID` | Stated on work order and receipt forms |
| 10 | VendorProduct: `last_receipt_cost`, `maximum_order_quantity` | `Purchasing_ProductVendor.LastReceiptCost`, `.MaxOrderQty` | Sibling of standard price; a known wrong-link pair |
| 11 | Value type PurchaseOrderNumber for a written form such as a prefix plus the id | no column; the id column | Documents write the purchase order as a document number |
| 12 | Single-valued marking checked on every amount, date and quantity relationship | — | Two stated values for one record mean an earlier value and a value in force |

Not proposed: audit fields (row id, modified date), person and address details, the document store tables, bill of materials, inventory bins. No document type in scope states them.

## 3. What the user decides

1. Approve items 1 to 12, or strike the ones that are wrong for the business.
2. Say whether any entity or name in section 1 should change.

After the decision the controller writes the approved items into the two files, runs `check_reference.py` and the official Apache Ossie validator, and records the result. Until then Pipeline A measurements with the foundation use the files as they are today.
