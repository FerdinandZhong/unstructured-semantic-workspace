# Financial Services reference ontology

This folder holds the hand-written reference ontology for the Financial Services dataset (task T3.1). It is a review candidate, not an approved model. Pipeline B is later scored against it. The data is synthetic. No file here changes the live model.

## Files

| File | What it is |
| --- | --- |
| `finance_ontology.yaml` | The ontology, in the OSSIE Layer 4 shape of the demo pack. Entity types, value types, relationships, two `derived_by` rules, and `ai_context` with English and Chinese synonyms. It names no table. |
| `finance_model.mapping.yaml` | OSSIE mapping document from the model `finance_workbook_demo` to the ontology. Every expression is a real `Dataset.Field`. |
| `finance_evidence.mapping.yaml` | **Our extension, not OSSIE.** Which relationship a labelled field, a clause or a call turn states, with value type, unit and entity key. Identity links stay proposals until a person approves them. |
| `model_review.md` | The finance model compared with the pack's practice. |
| `model_overlay.proposed.yaml` | Concrete proposed changes. Part A is additive. Part B needs your approval. All items applied on 26 November 2026; each item has a status. |
| `coverage.md` | Each of the 101 catalog concepts mapped to an ontology element or "not modelled" with a reason. |
| `check_reference.py` | Consistency check (standard library and PyYAML). Run `.venv-v2/bin/python demo_data/finance/ontology/check_reference.py`. |

The Manufacturing reference in `demo_data/manufacturing/ontology/` uses the same file shapes.

## Entities

```
                         +-------------------+         +----------------------+
                         | RelationshipMgr   |<--------| CoverageAssignment   |
                         | id, branch, level |  manager| role, starts_on      |
                         +-------------------+         +----------+-----------+
                                                                  | customer
   +---------+  home_branch  +-----------------------------+      |
   | Branch  |<--------------| Customer                    |<-----+
   | code    |               | id (no name), type, segment,|
   +---------+               | risk_rating, industry       |<--------------------+
        ^                    +-----------------------------+   (identity links,  |
        | held_at                ^ held_by       ^ by_customer  approval only)   |
   +----+-------------------+    |               |                               |
   | Account                |----+               |          +--------------------+---+
   | number, product, ccy,  |<-----------+       |          | Document  concerns     |
   | status (no balance)    |  on_account|       |          | Commitment on_account  |
   +------------------------+            |       |          | Facility   granted_to  |
                                    +----+-------+------+   | Allegation about       |
                                    | Transaction       |   +------------------------+
                                    | amount, currency, |
                                    | date, direction   |   +-----------------------------+
                                    +-------------------+   | SuspiciousTransactionReport |
                                    kinds: Casa (Large),    |  ReportedTransaction        |
                                    CreditCard, Loan,       |  ReportedAccount  same_as ->Account  (approval only)
                                    Investment, Fx, Lc      |  ReportedEntity   same_as ->Customer (approval only)
                                                            +-----------------------------+
```

Every workbook fact is recorded per business snapshot (`recorded_on`, one source batch). Report forms are not snapshots.

## Ontology element to source

| Ontology element | Source |
| --- | --- |
| Customer and its relationships | `Customers` dataset; no name column exists |
| HighRiskCustomer (`derived_by`) | metric `high_risk_customers` (candidate, not certified) |
| Account | `Accounts` dataset |
| Branch | `BranchCode` on Customers, Accounts, RelationshipManagers and transactions; no branch master |
| RelationshipManager | `RelationshipManagers`, plus level and department from `RMHierarchy` |
| CoverageAssignment | `Customer_RM_Relationship` |
| Transaction and six kinds | `CASA_Txn`, `CreditCard_Txn`, `Loan_Txn`, `Investment_Txn`, `Treasury_FX_Txn`, `Treasury_LC_Txn` |
| LargeCasaTransaction (`derived_by`) | metric `large_casa_transaction_count` (candidate, not certified) |
| SuspiciousTransactionReport, ReportedTransaction | `STR_Transaction` |
| ReportedAccount, ReportedEntity | `STR_AccountEntity` (two groups that share a row by position only) |
| `same_as` identity relationships | model instruction "identity decisions need a separate review" |
| Document | `Document ID`, `Date` and `Entity scope` lines of FIN-001 to FIN-012 |
| Commitment | numbered clauses with a bound on account activity: FIN-001 4.1, 4.2; FIN-002 3.1; FIN-003 3.1 to 3.3; FIN-004 3.4, 3.5; FIN-005 3.1 to 3.3; FIN-006 3.1, 3.2; FIN-007 3.1, 3.2; FIN-009 3.3; FIN-012 3.1, 3.2. FIN-010 3.1 to 3.3 certify FIN-001/FIN-002 terms |
| Facility | FIN-001 section 3 |
| Allegation | FIN-005 3.5 (third-party claim), FIN-009 3.2 (hypothesis); model instruction "preserve recorded risk separately from allegations" |
| Value types with `requires` | observed values listed in the model and the overlay (`values:`) |
| Value synonyms | overlay values; English and Chinese wording added here (assumptions flagged in the file) |

## Left out, and why

- **Customer name.** The data holds none. The instructions say a name question is answered "not held", never by filtering the ID.
- **Balance of a workbook account.** Not held. Only a report form states a balance (`ReportedAccount.balance`).
- **Time-indexed attributes.** OSSIE has no relationship that varies by date. Attributes are recorded per business date (`recorded_on`). The query picks one date. Without a date in the question, the latest date is an assumption, shown separately.
- **Rules no source certifies.** Customer value tiers, structuring, dormancy, enhanced due diligence. The ontology invents no threshold.
- **One-document terms.** Fees, card interest, cash advance limit, hedging terms, maturity. See `coverage.md`, reason R3.
- **Most report-form codes.** Their code lists are not supplied. 20 form fields stay unmapped.
- **The synthetic RM call transcript.** Its party is not a workbook customer, so no turn can be linked.
- **Commitment compliance as a rule.** "Credit turnover" now has a metric (`casa_credit_turnover`, B9, 26 November 2026) per business date; a period sum and the rule itself are not certified.

## Open questions for you

1. Answered 26 November 2026: the segment value synonyms are approved as proposed ("private banking / 私人银行" `Private`, "priority banking / 优先理财" `Priority`, "premier / 尊享客户" `Premier`, "retail / 零售客户" `Retail`). `CBK` and `CMB` stay unmapped.
2. Segment `Corporate` occurs on 7 Individual customers (6 November 2026). Is that a data defect, or a segment meaning?
3. Do `HighRiskCustomer` (RiskRating = High) and `LargeCasaTransaction` (amount > 50000 in its own currency) count as certified rules? Should 50000 differ by currency?
4. Answered 26 November 2026: CR means credit and DR means debit in this source. B9 (`casa_credit_turnover`) and the value synonyms `贷记` and `借记` are applied.
5. Is an expectation (FIN-003 "expected activity") or a call-note promise (FIN-005) a `Commitment`, or a separate concept?
6. Is the Customer ID a document states enough to approve `Document.concerns`, or must a reviewer see an independent identifier (as the finance README says for external parties)?
7. Should `ReportedEntity` gain the R7 fields (assets under management, outstanding loans, legal entity type)?

## Example questions

Each answer resolves terms through `ai_context` first. Totals come from SQL through the model mapping. Document values come from approved links only. "Assumed" lists what the system adds; the restated question never contains it.

| # | Question | How it resolves |
| --- | --- | --- |
| 1 | How many private banking customers? / 私人银行客户有多少？ | "private banking" / "私人银行" is a value synonym of `CustomerSegment` = `Private`. "customers" / "客户" is `Customer`. Count distinct `Customer.id` (`Customers.CustomerID`) with `Customer.segment` = `Private`, metric `customers_on_business_date` (B1 applied 26 November 2026). Assumed: one source batch; business date 6 November 2026, the latest. Never add the three dates. |
| 2 | Is there a customer named X? / 有没有叫 X 的客户？ | `Customer` has no name relationship. Answer: "Not held. Customers are identified by Customer ID." Never filter `Customer.id` = X. Never search `ReportedTransaction.counterparty_name`; a counterparty is not a customer. |
| 3 | Total balance by currency / 按币种的总余额 | No workbook relationship holds a balance. Answer: "Not held for workbook accounts." Show the nearest facts with their labels: transaction value per currency (flows, not balances), and the balances report forms state (`ReportedAccount.balance` by `balance_currency`). Never sum transactions into a balance, and never add currencies. |
| 4 | Which customers does a suspicious transaction report name? / 可疑交易报告涉及哪些客户？ | The path is `ReportedAccount.same_as` -> `Account.held_by` -> `Customer`, or `ReportedEntity.same_as` -> `Customer`. Both are identity relationships. With no approved link the answer is: "No approved link. The reports state N accounts and N entities; none is linked to a customer." A matching account string is a proposal, not an answer. |
| 5 | Total CASA transaction value in USD on 6 November 2026 / 2026年11月6日美元活期储蓄交易金额合计 | "CASA" / "活期储蓄" is `CasaTransaction`; "USD" / "美元" is `Currency` = `USD`; "value" / "金额" is `Transaction.amount`. Metric `casa_transaction_value` with the date and currency from the question. Assumed: one source batch. |
| 6 | How many high-risk customers? / 高风险客户有多少？ | "high-risk customer" / "高风险客户" is `HighRiskCustomer`, `derived_by` `Customer.risk_rating == 'High'`. Answer 0, with "No customer is rated High in this data." An `Allegation` never counts. Assumed: latest business date. |
| 7 | What is the facility limit in FIN-001? / FIN-001 的授信额度是多少？ | The document ID scopes the question. "facility limit" / "授信额度" is `Facility.limit` with `limit_currency`. Read from the approved link on FIN-001 3.1, cited. No table is used. |
| 8 | Did the customer of FIN-002 meet its credit turnover covenant? / FIN-002 的贷记流水承诺是否达成？ | `Commitment` FIN-002 3.1 (FIN-001 4.1 `replaced_by` FIN-002 3.1): `credit_turnover`, `at_least`, 45,000 USD, period 4 to 6 November 2026. The check needs the approved `on_account` link and the credit turnover measure `casa_credit_turnover` (B9, applied 26 November 2026). Until the link exists, state the commitment and say the check is not available. |
