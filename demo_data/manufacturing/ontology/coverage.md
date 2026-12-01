# Coverage of the concept catalog and the model

Catalog: the 95 concepts of the published Manufacturing release, Pipeline B, exported 25 November 2026.
43 concepts map to an ontology element. 52 are not modelled, each with a reason.
"Not modelled" means the reference leaves it out on purpose. It does not mean the concept is wrong.

Rules used to decide:
- A concept that names a thing with identity becomes an entity type.
- A concept that names a value of one thing becomes a relationship of that thing.
- A ratio or a sum stays a model metric. The ontology does not repeat metrics.
- A stated threshold is not a rule. It becomes a query condition when a question uses it.
- A narrative obligation without a value is not modelled. Passages still answer it.
- A concept no acceptance case or demo question needs is left out to keep the reference small.

| Catalog concept | Label | Catalog type | Ontology element | Note |
| --- | --- | --- | --- | --- |
| `bill_of_materials` | Bill of materials | attribute | not modelled | Bill of materials is a product-structure question; no document in the pack states a BOM value and no acceptance case needs it. Add Product.has_component when one does. |
| `component_quantity` | Component quantity per assembly | measure | not modelled | Same as bill_of_materials. |
| `customer_identifier` | Customer account identifier | attribute | Customer.nr, Customer.account_number | Two keys: CustomerID and AccountNumber (客户编号). |
| `customer_po_reference` | Customer purchase order reference | attribute | SalesOrder.customer_po_reference | Also resolves Contract.covers_order from 买受人采购单号. |
| `delivery_promise` | Promised delivery date | event | ContractLine.delivery_deadline | The promise lives in the contract; SalesOrder.due_date is the table counterpart (compare_with). |
| `doc:agreement-duration` | agreement duration | obligation | not modelled | MFG-ZH-04 states it (2024-01-01 to 2025-12-31); not in the acceptance cases. Candidate: Contract.end_date. |
| `doc:agreement-termination-notice-period` | agreement termination notice period | obligation | not modelled | MFG-ZH-04 第五条 (90 days). Candidate: Contract.termination_notice_period (DayCount). |
| `doc:amendment-notice-period` | amendment notice period | obligation | not modelled | Clause-level obligation; no question needs it. |
| `doc:buyer-party` | buyer party | party | Contract.with_customer | The catalog links it to PurchaseOrderID; that link is wrong. |
| `doc:calendar-year-period` | calendar year period | measure | Year (value type) | Used by SalesOrder.in_year and by ContractLine.minimum_annual_quantity. |
| `doc:color` | Color | attribute | Product.color |  |
| `doc:contract` | contract | obligation | Contract (entity type) | The catalog definition (a penalty) does not match the label; the entity follows the label. |
| `doc:contract-obligation-to-raise-objections-to-specifications` | contract obligation to raise objections to specifications | obligation | not modelled | Narrative obligation without a value. |
| `doc:contract-obligation-to-respond-to-objections` | contract obligation to respond to objections | obligation | not modelled | Narrative obligation without a value. |
| `doc:contract-obligation-to-use-own-materials` | contract obligation to use own materials | obligation | not modelled | Narrative obligation without a value. |
| `doc:contracting-party` | contracting party | party | Contract.with_customer, Contract.with_vendor | The catalog definition (a daily penalty) does not match the label. |
| `doc:covered-product-scope` | covered product scope | attribute | ContractLine.of_product | The products a contract covers are its lines. |
| `doc:customer` | customer | party | Customer (entity type) | Same entity as the table customer; resolved by 客户编号. |
| `doc:customer-acceptance-period` | customer acceptance period | obligation | Contract.inspection_period | 检验期限. The English documents call it acceptance. |
| `doc:customer-complaint-rate` | customer complaint rate | measure | not modelled | No table fact; a stated threshold only. Candidate when a question needs it. |
| `doc:customer-minimum-order-quantity-commitment` | customer minimum order quantity commitment | obligation | ContractLine.minimum_annual_quantity |  |
| `doc:customer-sales-forecast` | customer sales forecast | measure | not modelled | Stated in one pack-2 document only; no question. |
| `doc:damage-reporting-obligation` | damage reporting obligation | obligation | not modelled | Narrative obligation. |
| `doc:delivery-obligation` | delivery obligation | obligation | ContractLine.delivery_deadline, ContractLine.quantity |  |
| `doc:document-confidentiality-obligation` | document confidentiality obligation | obligation | not modelled | Narrative obligation. |
| `doc:document-retention-period` | document retention period | measure | not modelled | No question needs it. |
| `doc:inspection-sampling-rate` | inspection sampling rate | obligation | not modelled | No question needs it. |
| `doc:last-receipt-cost` | Last receipt cost | attribute | not modelled | Purchasing_ProductVendor.LastReceiptCost; left out to keep VendorProduct small. |
| `doc:manufacturing-instructions` | Manufacturing instructions | attribute | not modelled | XML text on the product model; no question. |
| `doc:maximum-stock-limit` | maximum stock limit | obligation | not modelled | No question needs it. |
| `doc:minimum-inventory-on-order` | minimum inventory on order | obligation | not modelled | No question needs it. |
| `doc:minimum-production-start-target` | minimum production start target | obligation | not modelled | Stated threshold with no certified rule; a question threshold applies to WorkOrder.requested_quantity. |
| `doc:minimum-production-start-target-for-part` | minimum production start target for part | obligation | not modelled | As above. |
| `doc:minimum-purchase-commitment` | minimum purchase commitment | obligation | ContractLine.minimum_annual_quantity | MFG-001 and MFG-ZH-04 state it per product and year. |
| `doc:order-dispatch-promise` | order dispatch promise | obligation | ContractLine.delivery_deadline | A dispatch date and a delivery date differ; the reference keeps one relationship until a document needs both. |
| `doc:order-frequency-target-obligation` | order frequency target obligation | obligation | not modelled | No question needs it. |
| `doc:ownership-transfer-event` | ownership transfer event | event | not modelled | Narrative clause. |
| `doc:part-discard-limit` | part discard limit | obligation | not modelled | Stated threshold; see minimum-production-start-target. |
| `doc:price-cap` | price cap | obligation | not modelled | No question needs it. |
| `doc:price-measure` | price measure | measure | VendorProduct.standard_price | The catalog definition mixes usual and last price. |
| `doc:product-discard-limit` | product discard limit | obligation | not modelled | Stated threshold. |
| `doc:product-guarantee` | product guarantee | obligation | Contract.warranty_period | The guarantee as a whole is narrative; its period is modelled. |
| `doc:product-scrap-target` | product scrap target | obligation | not modelled | Stated threshold on the metric production_scrap_rate; a threshold is a query condition, not a rule. |
| `doc:product-specification-target` | product specification target | measure | not modelled | MFG-ZH-03 第四条 states a build-time cap; candidate ContractLine.max_build_days. |
| `doc:product-style` | Product style | attribute | not modelled | Production_Product.Style; no question needs it. |
| `doc:product-yield-target` | product yield target | obligation | not modelled | Stated threshold. |
| `doc:production-completion-obligation` | production completion obligation | obligation | not modelled | Narrative obligation. |
| `doc:purchase-order-subtotal` | Purchase order subtotal | measure | not modelled | Purchasing_PurchaseOrderHeader.SubTotal; PurchaseOrder.total_due is kept instead. |
| `doc:quotation-validity-period` | quotation validity period | measure | not modelled | Quotations are not contracts here; no question. |
| `doc:rejection-limit-obligation` | rejection limit obligation | obligation | not modelled | Stated threshold. The proposed metric purchase_rejection_rate gives the measured side. |
| `doc:rejection-rate-target-obligation` | rejection rate target obligation | obligation | not modelled | As above (MFG-ZH-06 第四条, 2.00%). |
| `doc:rush-order-lead-time` | rush order lead time | obligation | not modelled | No question needs it. |
| `doc:size` | Size | attribute | not modelled | Production_Product.Size; left out to keep Product small. Add Product.size when a question needs it. |
| `doc:spend-target-obligation` | spend target obligation | obligation | not modelled | No question needs it. |
| `doc:stock-recount-schedule` | stock recount schedule | event | not modelled | No question needs it. |
| `doc:supplier-lead-time-promise` | supplier lead-time promise | obligation | ContractLine.lead_time | MFG-006 and MFG-ZH-06. |
| `doc:supplier-payment-terms` | supplier payment terms | obligation | Contract.payment_term |  |
| `doc:warranty-claim-eligibility` | warranty claim eligibility | obligation | not modelled | Narrative condition. |
| `doc:warranty-claim-processing-time` | warranty claim processing time | obligation | not modelled | No question needs it. |
| `doc:warranty-duration` | warranty duration | measure | Contract.warranty_period | Document-only. The catalog links it to ProductID and ProductNumber; those links are wrong. |
| `doc:weight` | Weight | attribute | not modelled | Production_Product.Weight; left out to keep Product small. |
| `doc:work-order-scrap-cause` | work order scrap cause | attribute | not modelled | Production_ScrapReason; no question. |
| `doc:work-order-start-date` | Work order start date | event | WorkOrder.start_date |  |
| `doc:work-order-step-cost` | work order step cost | measure | not modelled | Work-order routing is not modelled. |
| `doc:work-order-step-machine-hours` | work order step machine hours | measure | not modelled | Work-order routing is not modelled. |
| `engineering_change` | Engineering change number | obligation | not modelled | Product documents (Production_Document) are not modelled; no question needs them. |
| `expected_receipt_date` | Expected receipt date | event | PurchaseOrderLine.due_date |  |
| `inventory_position` | Reported inventory quantity | measure | not modelled | The model metric inventory_units answers it; no entity or document fact needs it. Candidate: InventoryPosition(product, location). |
| `list_price` | List price | attribute | Product.list_price |  |
| `manufacturing_lead_time` | Days to manufacture | attribute | Product.days_to_manufacture |  |
| `maximum_order_quantity` | Maximum order quantity | measure | not modelled | Kept small: VendorProduct.min_order_quantity is modelled as the example of supply terms. |
| `minimum_order_quantity` | Minimum order quantity | measure | VendorProduct.min_order_quantity |  |
| `order_date` | Order date | event | SalesOrder.order_date, PurchaseOrder.order_date | One catalog concept, two relationships: the catalog mixes sales and purchase orders. |
| `order_total` | Order total due | measure | PurchaseOrder.total_due, SalesOrder.total_due |  |
| `ordered_quantity` | Sales ordered quantity | measure | SalesOrderLine.quantity |  |
| `product` | Product | attribute | Product (entity type) | The catalog treats it as an attribute matched to Product.Name; here it is an entity identified by ProductID with name and number. |
| `product_document` | Product document | attribute | not modelled | See engineering_change. |
| `product_identifier` | Product identifier | attribute | Product.nr, Product.number |  |
| `production_scrap` | Production scrap rate | measure | not modelled | Metric production_scrap_rate in the model; a ratio is a metric, not a relationship. |
| `production_volume` | Production requested units | measure | WorkOrder.requested_quantity | Metric production_requested_units sums it. |
| `purchase_order` | Purchase order | attribute | PurchaseOrder (entity type) |  |
| `received_quantity` | Received quantity | measure | PurchaseOrderLine.received_quantity |  |
| `reseller_store` | Reseller store | attribute | ResellerStore (entity type) |  |
| `safety_stock` | Safety stock level | measure | not modelled | No question or document needs it. |
| `sales_order` | Sales order | attribute | SalesOrder (entity type) |  |
| `scrap_quality_context` | Reported production scrap | measure | WorkOrder.scrapped_quantity |  |
| `shipment_date` | Shipment date | event | SalesOrder.ship_date |  |
| `supplier` | Supplier | party | Vendor (entity type) |  |
| `supplier_identifier` | Supplier identifier | attribute | Vendor.nr, Vendor.account_number |  |
| `supplier_lead_time` | Average supplier lead time | measure | VendorProduct.average_lead_time | The contract promise is ContractLine.lead_time; the two start at different events. |
| `supplier_unit_price` | Supplier unit price | attribute | PurchaseOrderLine.unit_price, VendorProduct.standard_price | The catalog definition mixes both. |
| `tax_amount` | Tax amount | measure | not modelled | Order tax is not needed by any rule kept here (TotalDue = SubTotal + TaxAmt + Freight was left out to stay small). |
| `unit_of_measure` | Unit of measure | attribute | not modelled | Units are handled in the evidence mapping (units) and in the model field units; no relationship needs a UnitOfMeasure entity. |
| `unit_price` | Unit price | measure | SalesOrderLine.unit_price | Contract counterpart: ContractLine.unit_price. |
| `vendor_credit_rating` | Vendor credit rating | attribute | Vendor.credit_rating |  |

## Catalog problems found on the way

- `doc:contract` and `doc:contracting-party` carry definitions of a penalty, not of a contract or a party.
- `doc:warranty-duration` links to Production_Product.ProductID and ProductNumber. No table holds a warranty.
- `doc:buyer-party` links to Purchasing_PurchaseOrderHeader.PurchaseOrderID. A buyer is a party, not an order.
- `doc:agreement-duration`, `doc:covered-product-scope`, `doc:minimum-purchase-commitment` and `doc:supplier-payment-terms` link to Production_Product.ListPrice.
- No concept has a parent and no concept relates to another. The ontology supplies both.

## Model datasets no ontology element uses

`check_reference.py` lists them. 12 of 25 datasets are used by an expression.
Production_ProductSubcategory is used indirectly: Product.in_category joins through it to Production_ProductCategory.

| Dataset | Why left out |
| --- | --- |
| Person_Address | Addresses answer no acceptance question. |
| Person_BusinessEntity | A technical party key with no business attribute. |
| Person_Person | Person names are personal data. Individual customers stay nameless here. |
| Production_BillOfMaterials | See `bill_of_materials` above. |
| Production_Document, Production_ProductDocument | Product documents answer no question. |
| Production_Location | Only inventory and routing use it; both are left out. |
| Production_ProductInventory | The metric inventory_units answers stock questions. |
| Production_ProductSubcategory | Join path only (see above). |
| Production_ScrapReason | No question needs the reason. |
| Production_UnitMeasure | Units are text in descriptions and in the evidence mapping. |
| Production_WorkOrderRouting | Routing steps answer no question. |
| Purchasing_ShipMethod | Contracts name a transport mode in words; no link to this table is stated. |
