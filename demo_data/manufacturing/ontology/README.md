# Manufacturing reference ontology (task T3.1)

Hand-written review candidate in the Apache Ossie (OSSIE) Layer 4 shape. Not approved.
It is the example the user reviews. It is also the target that Pipeline B will be scored against (task T3.4).
Data is synthetic: the Microsoft AdventureWorks sample and the demo contracts. No file here is read by the runtime.
Plan: `docs/plans/2026-11-25-v2-ontology-ask-review.md`, sections 3 (W3) and 4b.

## Files

| File | What it is |
| --- | --- |
| `manufacturing_ontology.yaml` | The ontology. Entity types with identity, value types, relationships with multiplicity and sentence forms, six `derived_by` rules, and root `ai_context` with English and Chinese synonyms. Names no table. |
| `manufacturing_model.mapping.yaml` | OSSIE mapping document. Binds ontology relationships to fields of `../semantics/manufacturing.ossie.yaml`. |
| `manufacturing_evidence.mapping.yaml` | Our extension, not OSSIE. Says how document passages state a relationship, which unit they use, and which entity a stated value belongs to. An approved passage link is checked against it. |
| `model_review.md` | Our semantic model compared with the OSSIE pack. |
| `model_overlay.proposed.yaml` | The concrete model changes the review proposes. Part A is additive. Part B needs approval. All items applied on 26 November 2026; each item has a status. |
| `coverage.md` | Each of the 95 catalog concepts: the ontology element it maps to, or why it is left out. Model datasets no element uses. |
| `check_reference.py` | Consistency check (standard library and PyYAML). Run `python check_reference.py`. |

## Entity diagram

```
                     ProductModel
                          ^ of_model
                          |
 Category <-in_category- Product <---------------------+------------------+-----------------+
                          ^  ^  ^                      |                  |                 |
                 of_product  |  | product              | builds           | of_product      | of_product
                          |  |  |                      |                  |                 |
 SalesOrderLine ----------+  |  VendorProduct --vendor--> Vendor <--from_vendor-- PurchaseOrder <--in_order-- PurchaseOrderLine
      | in_order             |                             ^
      v                      |                             | with_vendor
 SalesOrder --placed_by--> Customer --via_store--> ResellerStore
   ^   (LateSalesOrder        ^
   |    extends SalesOrder)   | with_customer
   | covers_order             |
 Contract ---------------------+   Contract --amends--> Contract
   ^ in_contract
   |
 ContractLine --of_product--> Product          WorkOrder --builds--> Product
```

Contract and ContractLine are document-only. Their values come from passages, never from tables.

## Ontology element to source

| Element | Source |
| --- | --- |
| Product (nr, number, name, color, list_price, standard_cost, days_to_manufacture) | Production_Product fields |
| Product.of_model, ProductModel | Production_Product.ProductModelID, Production_ProductModel |
| Product.in_category | Production_ProductCategory.Name, through Production_ProductSubcategory |
| Customer (nr, account_number, via_store) | Sales_Customer.CustomerID, AccountNumber, StoreID |
| ResellerStore (nr, name) | Sales_Store.BusinessEntityID, Name |
| Vendor (nr, account_number, name, credit_rating) | Purchasing_Vendor fields |
| VendorProduct (vendor, product, average_lead_time, standard_price, min_order_quantity) | Purchasing_ProductVendor fields; composite identity |
| SalesOrder (nr, number, placed_by, dates, subtotal, total_due, customer_po_reference) | Sales_SalesOrderHeader fields |
| SalesOrder.in_year, SalesOrder.through | Expressions over OrderDate and OnlineOrderFlag |
| SalesOrderLine (nr, in_order, of_product, quantity, unit_price, discount, line_total) | Sales_SalesOrderDetail fields |
| PurchaseOrder, PurchaseOrderLine | Purchasing_PurchaseOrderHeader, Purchasing_PurchaseOrderDetail fields |
| WorkOrder | Production_WorkOrder fields |
| LateSalesOrder rule | Model metric late_dispatch_orders (ShipDate > DueDate) |
| SalesOrderLine.line_total rule | Source computed column, stated in the overlay description of LineTotal |
| PurchaseOrderLine.line_total and stocked_quantity rules | Source computed columns, stated in the overlay descriptions |
| Contract.document, contract_number, signing_date, effective_date | Document header fields (文件编号, 合同编号, 签订日期, 生效) |
| Contract.with_customer, with_vendor, covers_order | Document labels 客户编号, 供应商编号, 买受人采购单号, resolved to table keys |
| Contract.total_amount | 合同总额, 合计金额 (catalog: order_total family; table counterpart SalesOrder.subtotal) |
| Contract.warranty_period | 质量保证期, 质量负责期限 (catalog: doc:warranty-duration) |
| Contract.inspection_period | 检验期限 (catalog: doc:customer-acceptance-period) |
| Contract.payment_term | 付款期限 (catalog: doc:supplier-payment-terms) |
| Contract.amends | 原合同 in amendments (MFG-ZH-05, MFG-003) |
| ContractLine (line_nr, of_product, quantity, unit_price, line_amount, delivery_deadline) | One row of the item table: 序号, 规格型号, 数量, 单价, 金额, 交货期限 |
| ContractLine.minimum_annual_quantity | 年度最低采购量 (catalog: doc:minimum-purchase-commitment) |
| ContractLine.lead_time | 标准交货周期 (catalog: doc:supplier-lead-time-promise) |

## Deliberately left out

- Bills of materials, inventory, product documents, addresses. No acceptance case needs them. `coverage.md` lists each.
- Person names. They are personal data. Individual customers therefore have no name here.
- Stated thresholds (scrap target, rejection limit, discard limit). A threshold is a query condition, not a rule. Only a certified rule is a `derived_by`.
- A rule "contract total = sum of line amounts". The documents state both values. Ask may compare them, but no document states the sum as a rule.
- Metrics. Ratios and sums stay in the model. The ontology does not repeat them.

## Open questions for the user

1. Contract identity. A contract is identified by its document id (MFG-ZH-01). The contract number is optional. Is that right?
2. Amendments. The reference says the latest effective amendment wins, as MFG-ZH-05 states. Then "the total of MFG-ZH-01" is 7303.056 after 1 October 2024, not 5872.614. Acceptance case E3 expects 5872.614. Should the answer give the stated original value, the current value, or both?
3. Customer name. Only reseller stores have a name. Should "a customer named X" check store names only, and say so? Or should individual customers' person names count too?
4. Warranty scope. MFG-ZH-01 states one warranty for the whole contract. The reference puts it on Contract, not on ContractLine. A product question checks that the product is a line of that contract. Is that right?
5. Currency. Contracts state USD. Tables record no currency. The evidence mapping uses USD for contract amounts only. Is it acceptable to compare them with table amounts without a currency?
6. Rules. Six rules come from the model or from source computed columns. None is certified by a business owner. Should they stay as `derived_by`, or move to descriptions until someone certifies them?
7. Is `Date` a built-in value type in OSSIE? Task T3.2 runs the official validator and will tell.

## Eight example questions

Each line: terms matched -> relationship -> mapping -> lookup.

1. **"MFG-ZH-01中Touring-1000 Blue, 46 的产品质保期是多久"**
   MFG-ZH-01 -> Contract.document; Touring-1000 Blue, 46 -> Product.name; 质保期 -> Contract.warranty_period.
   Scope: a ContractLine of MFG-ZH-01 has of_product = that product (the row whose 规格型号 is BK-T79U-46, resolved through Product.number to ProductID 966).
   Evidence mapping: approved link Contract.warranty_period, entity {document: MFG-ZH-01}. Answer 12 months, citing clause 十五. No amendment changes it.
2. **"MFG-ZH-01提到的产品价格总额是多少"**
   价格总额 -> Contract.total_amount. Evidence lookup: 5872.614 USD in clause 三. The three ContractLine.line_amount links are cited beside it.
   MFG-ZH-05 amends the total (see open question 2).
3. **"How many units of Touring-1000 Blue, 46 were sold in 2024?"**
   units sold -> SalesOrderLine.quantity (model metric sales_ordered_units); product name -> Product.name; 2024 -> SalesOrder.in_year.
   Model mapping: `SUM(Sales_SalesOrderDetail.OrderQty)` joined to Production_Product on ProductID and to Sales_SalesOrderHeader on SalesOrderID, `WHERE Production_Product.Name = 'Touring-1000 Blue, 46' AND EXTRACT(YEAR FROM Sales_SalesOrderHeader.OrderDate) = 2024`.
4. **"Is there a customer named 'customer 3'?"**
   customer name -> ResellerStore.name (via Customer.via_store). Model mapping: `EXISTS (SELECT 1 FROM Sales_Store WHERE Name = 'customer 3')`.
   Answer "No", and say that individual customers carry no name in this data. Never filter CustomerID with a name (case E4).
5. **"合同 SC-ZH-2024-057159 的合同总额与销售订单 SO57159 的金额是否一致？"**
   合同编号 value -> Contract.contract_number; 合同总额 -> Contract.total_amount (passage); SO57159 -> SalesOrder.number.
   compare_with in the evidence mapping names SalesOrder.subtotal -> `Sales_SalesOrderHeader.SubTotal`. Both sides are shown. Yes, both are 5872.614.
6. **"What is the delivery deadline of FR-T98Y-50 in MFG-ZH-01 now?"**
   FR-T98Y-50 -> Product.number; delivery deadline -> ContractLine.delivery_deadline.
   Evidence: line 3 of MFG-ZH-01 states 2024年10月11日. MFG-ZH-05 (amends MFG-ZH-01, effective 2024-10-01) states 2024年10月25日 for the same line key. The later amendment wins. The table counterpart SalesOrder.due_date still shows 2024-10-11.
7. **"框架协议中 Mountain-200 Black, 38 的协议单价是多少？"**
   框架协议 -> Contract; 协议单价 -> ContractLine.unit_price; product name -> Product.name.
   Evidence: the line of MFG-ZH-04 whose 规格型号 matches the product. Answer 2294.99 USD. Product.list_price (`Production_Product.ListPrice`) may be shown as context.
8. **"2024年线上渠道的销售额是多少"**
   线上 -> value synonym of SalesChannel `online`; 渠道 -> SalesOrder.through; 销售额 -> model metric sales_line_revenue (Chinese synonym, applied 26 November 2026); 2024 -> SalesOrder.in_year.
   Model mapping: `SUM(Sales_SalesOrderDetail.LineTotal)` joined to the header, `WHERE CASE WHEN OnlineOrderFlag THEN 'online' ELSE 'reseller' END = 'online' AND EXTRACT(YEAR FROM OrderDate) = 2024`.

## Check

`python check_reference.py` parses every YAML file, checks every concept reference, identity, mapping expression and synonym key, runs the worked examples of the evidence mapping, and checks the proposed overlay against the live model. It prints counts and `PASSED`, or the errors and exit code 1.
