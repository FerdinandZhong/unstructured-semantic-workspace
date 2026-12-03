# Demo questions (Chinese contract samples)

Answers come from `links.json` and the AdventureWorks CSVs. Amounts are USD.

1. **Pure document lookup.** Efficient Cycling 的买卖合同中，买受人收到标的物后应在几日内完成检验？质量保证期多长？
   *In the Efficient Cycling sales contract, how many days does the buyer have to inspect the goods, and how long is the warranty?*
   Answer: 10 days to inspect, and 3 days to notify a defect. The warranty is 12 months. Source: MFG-ZH-01, clauses 十、检验 2 and 十五、质量保证期. No table holds these values.

2. **Document versus table (equal).** 合同 SC-ZH-2024-057159 的合同总额与销售订单 SO57159 的金额是否一致？
   *Does the total of contract SC-ZH-2024-057159 match sales order SO57159?*
   Answer: Yes. Both are 5872.614. The contract states USD 5872.614 in 三、费用. The table value is Sales_SalesOrderHeader.SubTotal = 5872.6140 for SalesOrderID 57159. It equals the sum of the three LineTotal values.

3. **Amended term.** Efficient Cycling 合同中 HL Touring Frame - Yellow, 50（FR-T98Y-50）现在的交货期限是哪天？原来是哪天？
   *What is the current delivery date for FR-T98Y-50 in the Efficient Cycling contract, and what was it originally?*
   Answer: 25 October 2024, under amendment MFG-ZH-05 第一条, effective 1 October 2024. The original date was 11 October 2024 (MFG-ZH-01). The table still shows DueDate 2024-10-11 for SalesOrderID 57159, and the order shipped on 2024-10-06.

4. **Amended quantity and total.** 补充协议生效后，Touring-1000 Blue, 46 的数量和合同总额是多少？
   *After the amendment, what are the quantity of Touring-1000 Blue, 46 and the contract total?*
   Answer: 3 units, up from 2, at an unchanged 1430.442. The line becomes 4291.326 and the contract total becomes 7303.056. Source: MFG-ZH-05 第二条 and 第三条. Sales_SalesOrderDetail 62911 still shows OrderQty 2, and SubTotal stays 5872.614.

5. **Document versus table (deliberate difference).** 加工合同承诺的 Road-650 Red, 44 生产周期，与产品记录的制造天数相比如何？
   *How does the build time promised in the processing contract for Road-650 Red, 44 compare with the product record?*
   Answer: The contract promises at most 3 days (MFG-ZH-03 第四条). Production_Product.DaysToManufacture is 4 for ProductID 762. The contract target is one day shorter than the record.

6. **Computed from the tables.** First Department Stores 2024 年是否达到框架协议中 Mountain-200 Black, 38 的最低采购量？
   *Did First Department Stores meet its 2024 minimum take for Mountain-200 Black, 38?*
   Answer: No. The minimum is 8 units (MFG-ZH-04 第二条). Its 2024 sales orders total 5 units: 1 on SO49850, 1 on SO55278 and 3 on SO61202. The shortfall is 3 units. Under 第三条, compensation is 10% of 3 × 2294.99 = 688.497. For Women's Mountain Shorts, S the minimum is 10, and 2024 orders total 10, so that commitment is met.

7. **Computed rate versus threshold.** Vista Road Bikes 2024 年的不合格率是否超过质量协议的上限？
   *Did Vista Road Bikes exceed the defect-rate threshold in 2024?*
   Answer: Yes. The threshold is 2.00% (MFG-ZH-06 第四条: rejected ÷ received in a calendar year). Its 2024 purchase orders show 411 rejected of 18,700 received, which is 2.20% (Purchasing_PurchaseOrderDetail joined to Purchasing_PurchaseOrderHeader, VendorID 1538).

8. **Price: contract versus actual.** 框架协议中 Mountain-200 Black, 38 的协议单价是多少？2024 年 11 月实际成交价是多少？
   *What is the agreed unit price of Mountain-200 Black, 38 in the framework agreement, and what was the November 2024 order price?*
   Answer: The agreed price is 2294.99 (MFG-ZH-04 第二条), equal to Production_Product.ListPrice for ProductID 782. SO61202 (29 November 2024) has UnitPrice 1376.994. 第四条 allows order-level discounts.

9. **Lookup with a table join.** Vista Road Bikes 供应的 LL Mountain Tire 标准交货周期是多少天？是否与供应商记录一致？
   *What is the standard lead time for LL Mountain Tire from Vista Road Bikes, and does it match the vendor record?*
   Answer: 19 days (MFG-ZH-06 第一条). It equals Purchasing_ProductVendor.AverageLeadTime = 19 for ProductID 928 and BusinessEntityID 1538.

10. **Refusal.** 示例自行车制造有限公司与 Blue Lake Cycle Trading 签订的合同约定的质量保证期是多少？
    *What warranty period does the contract with Blue Lake Cycle Trading set?*
    Answer: Refuse. No document and no table names Blue Lake Cycle Trading. The answer must say the party is not in the data and must not borrow a period from another contract.

## Traditional Chinese contract MFG-ZHTW-01 (recording, 1 December 2026)

MFG-ZHTW-01 is uploaded during the recording. It covers purchase order 4004. Answers come from `links.json` and the AdventureWorks CSVs. Amounts are USD.

11. **Simple, from the document.** MFG-ZHTW-01 採購契約的保固期間多長？賣方遲延交貨的違約金如何計算？
    *How long is the warranty in MFG-ZHTW-01, and how is the late-delivery penalty calculated?*
    Answer: 18 months from acceptance (第六條). For late delivery, the seller pays 1‰ of the price of the delayed part per day, capped at 10% of the total price; after 20 days of delay the buyer may rescind (第七條). No table holds these values.

12. **Simple, from the data.** 採購單 4004 的廠商是哪一家？採用哪種運送方式？何時出貨？
    *Which vendor is on purchase order 4004, which ship method does it use, and when did it ship?*
    Answer: Integrated Sport Products (VendorID 1636, account INTEGRAT0001). Ship method OVERSEAS - DELUXE (ShipMethodID 3). Order date 2024-11-02, ship date 2024-11-27 (Purchasing_PurchaseOrderHeader, Purchasing_Vendor, Purchasing_ShipMethod).

13. **Document plus data.** MFG-ZHTW-01 所載的價金與總計，是否與採購單 4004 的金額一致？
    *Do the price and total stated in MFG-ZHTW-01 match purchase order 4004?*
    Answer: Yes. The contract states 46383.00 before tax, tax 3710.64, freight 927.66 and a total of 51021.30 (第二條). Purchasing_PurchaseOrderHeader 4004 holds SubTotal 46383.0000, TaxAmt 3710.6400, Freight 927.6600 and TotalDue 51021.3000. The three LineTotal values (13471.50, 3849.00, 29062.50) sum to the SubTotal.

14. **Across the contract files.** MFG-ZHTW-01 的保固期間，與 MFG-ZH-06 品質保證及驗收協議的品質保證期各是多久？哪一份較長？
    *What are the warranty periods in MFG-ZHTW-01 and in the quality agreement MFG-ZH-06, and which is longer?*
    Answer: MFG-ZHTW-01: 18 months from acceptance (第六條). MFG-ZH-06: 12 months from acceptance (第六条). MFG-ZHTW-01 is longer by 6 months. The inspection periods also differ: 7 days (MFG-ZHTW-01 第四條) versus 5 days in MFG-ZH-06 第三条, extended to 10 days when performance sampling is needed.
    Needs `V2_ZH_SOURCES=1`: MFG-ZH-06 is a source only with that switch on (the scratch server has it on).

15. **Summary.** 請摘要 MFG-ZHTW-01 採購契約的重點。
    *Summarize the main terms of MFG-ZHTW-01.*
    Answer: Contract PC-TW-2024-004004, signed 2 November 2024, for purchase order 4004. Buyer 範例自行車製造有限公司 (synthetic); seller Integrated Sport Products. Three lines: Long-Sleeve Logo Jersey, M (LJ-0192-M) 350 × 38.49 = 13471.50; L (LJ-0192-L) 100 × 38.49 = 3849.00; XL (LJ-0192-X) 750 × 38.75 = 29062.50. Price 46383.00 before tax; total 51021.30 with tax and freight. Shipped by OVERSEAS - DELUXE on 27 November 2024; delivery by 2 December 2024. Acceptance within 7 days; replacement within 10 days; payment within 45 days of acceptance and invoice. Warranty 18 months. Late penalty 1‰ per day, capped at 10%; rescission after 20 days. Term to 31 December 2025.
