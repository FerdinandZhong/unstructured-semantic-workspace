# Coverage of the published concept catalog

The Finance catalog of 23 November 2026 holds 101 concepts. Pipeline B wrote it (`actor: pipeline-b`). 40 map to an ontology element. 61 are not modelled. Every reason below has a code.

## Reason codes

| Code | Reason |
| --- | --- |
| R1 | A report-form field that the model does not hold. The form extraction keeps only the fields in `STR_Transaction` and `STR_AccountEntity`. |
| R2 | A procedure, a policy sentence or boilerplate. It states no value that a question can check. |
| R3 | A term in one document only (fee, card terms, hedging terms, maturity). No table holds it, and no competency question asks it. Add it when a question needs it. |
| R4 | Personal data. The model excludes names, addresses, contact details and identity numbers on purpose. |
| R5 | A customer-level covenant (audited net worth, FIN-010 3.4). `Commitment` covers account activity only. No data could check it. |
| R6 | A monitoring indicator or a policy trigger. No certified rule states it, and the ontology invents no threshold. |
| R7 | The model holds the field (`IsBeneficialOwnerUnknown`, `LegalEntityType`, `TotalAssetsUnderMgt`, `OutstandingLoans`), but the reference leaves it out to stay small. Add it to `ReportedEntity` when a question needs it. |
| R8 | A call-transcript turn. Its party is not a workbook customer, so it cannot be linked. |
| R9 | The reporting institution is implied by every report. The model holds no identity for it. |

## Concept to ontology element

| Catalog concept | Type | Origin | Ontology element |
| --- | --- | --- | --- |
| `account` | attribute | both | Account |
| `account_status` | attribute | both | Account.status (AccountStatus) |
| `doc:alert-closure-obligation` | obligation | document | not modelled (R2) |
| `product` | attribute | both | Account.product_type, Account.product_subtype |
| `snapshot_date` | event | both | BusinessDate (recorded_on) |
| `doc:country-of-operation` | attribute | document | Customer.country_of_operation (same fact as the structured field) |
| `customer` | attribute | both | Customer |
| `customer_segment` | attribute | both | Customer.segment (CustomerSegment) |
| `customer_type` | attribute | both | Customer.type (CustomerType) |
| `doc:fee-schedule-obligation` | obligation | document | not modelled (R3) |
| `industry` | attribute | both | Customer.industry (IndustryCode) |
| `doc:loan-repayment-expectation` | obligation | document | Commitment (debit_total, transaction_count; FIN-012) |
| `doc:minimum-net-worth-obligation` | obligation | document | not modelled (R5) |
| `rm_assignment` | obligation | both | CoverageAssignment |
| `reported_account` | attribute | both | ReportedAccount |
| `reported_entity` | attribute | both | ReportedEntity |
| `risk_rating` | attribute | both | Customer.risk_rating (RiskRating) |
| `suspicious_transaction` | attribute | both | ReportedTransaction |
| `suspicious_transaction_amount` | measure | both | ReportedTransaction.amount |
| `transaction` | event | both | Transaction and its six kinds |
| `transaction_amount` | measure | both | Transaction.amount |
| `doc:transaction-limit-obligation` | obligation | document | Commitment (large_transaction_count) |
| `doc:account-balance` | measure | document | ReportedAccount.balance (form-stated). No workbook balance exists |
| `doc:account-dormancy-marking-event` | event | document | not modelled (R2) |
| `doc:account-involvement-status` | attribute | document | not modelled (R1) |
| `doc:account-maintained-with-reporting-institution` | attribute | document | ReportedAccount.maintained_with_reporter |
| `doc:account-opening-date` | measure | document | Account.opened_on |
| `doc:account-seizure-status` | attribute | document | not modelled (R1) |
| `doc:account-status-maintenance-obligation` | obligation | document | Commitment (account_status, required_status) |
| `doc:account-transaction-limit` | obligation | document | Commitment (transaction_count, large_transaction_count) |
| `doc:account-type-classification` | attribute | document | not modelled (R1) |
| `doc:adverse-media-report` | event | document | Allegation |
| `doc:amendment-return-obligation` | obligation | document | not modelled (R2) |
| `doc:banking-facility-agreement` | obligation | document | Facility, Document |
| `doc:branch-role-in-transaction` | attribute | document | not modelled (R1) |
| `doc:cash-advance-limit` | measure | document | not modelled (R3) |
| `doc:confidentiality-obligation` | obligation | document | not modelled (R2) |
| `doc:credit-transaction-obligation` | obligation | document | Commitment (credit_turnover, credit_transaction_count) |
| `doc:credit-turnover-requirement` | obligation | document | Commitment (credit_turnover) |
| `doc:customer-account-monitoring` | obligation | document | not modelled (R2) |
| `doc:customer-covenant` | obligation | document | Commitment |
| `doc:customer-identity-verification-process` | obligation | document | not modelled (R2) |
| `doc:dispute-investigation` | obligation | document | not modelled (R2) |
| `doc:document-confidentiality` | obligation | document | not modelled (R2) |
| `doc:document-retention-period` | measure | document | not modelled (R2) |
| `doc:enhanced-due-diligence-requirement` | obligation | document | not modelled (R6) |
| `doc:entity-address` | attribute | document | not modelled (R4) |
| `doc:entity-affiliation` | attribute | document | not modelled (R1) |
| `doc:entity-beneficial-owner-unknown-status` | attribute | document | not modelled (R7) |
| `doc:entity-contact-details` | attribute | document | not modelled (R4) |
| `doc:entity-financial-profile` | attribute | document | not modelled (R7) |
| `doc:entity-legal-entity-type` | attribute | document | not modelled (R7) |
| `doc:entity-legal-name` | attribute | document | not modelled (R4) |
| `doc:entity-political-exposure-status` | attribute | document | not modelled (R1) |
| `doc:entity-role-classification` | attribute | document | not modelled (R1) |
| `doc:entity-role-in-transaction` | attribute | document | not modelled (R1) |
| `doc:entity-status-of-relationship` | attribute | document | ReportedEntity.relationship_status |
| `doc:entity-tax-residency-unknown-status` | attribute | document | not modelled (R1) |
| `doc:expected-account-activity` | measure | document | Commitment (FIN-003 states expectations with the same measures; see open question 4) |
| `doc:facility-review-obligation` | obligation | document | Facility.review_interval_months |
| `doc:foreign-exchange-hedging-proposal` | obligation | document | not modelled (R3) |
| `doc:foreign-exchange-transaction-obligation` | obligation | document | Commitment (transaction_count on an FX account) |
| `doc:hedging-programme-terms` | attribute | document | not modelled (R3) |
| `doc:individual-customer-identity-details` | attribute | document | not modelled (R4) |
| `doc:interest-rate-on-unpaid-balances` | measure | document | not modelled (R3) |
| `doc:loan-account-identifier` | attribute | document | Account.number. The document's own loan reference is not modelled (R3) |
| `doc:loan-maturity-and-prepayment-condition` | obligation | document | not modelled (R3) |
| `doc:loan-repayment-obligation` | obligation | document | Commitment (debit_total, transaction_count) |
| `doc:measure-taken-on-account` | obligation | document | not modelled (R1) |
| `doc:minimum-card-spending-limit` | obligation | document | Commitment (card_spend, bound at_most; the clause is a maximum) |
| `doc:minimum-credit-deposit-obligation` | obligation | document | Commitment (credit_turnover) |
| `doc:minimum-credit-transaction-obligation` | obligation | document | Commitment (credit_transaction_count) |
| `doc:party-association` | attribute | document | not modelled (R1) |
| `doc:party-due-diligence-identifier` | attribute | document | not modelled (R1) |
| `doc:payment-obligation-during-dispute` | obligation | document | not modelled (R2) |
| `doc:payment-schedule-confirmation` | obligation | document | not modelled (R8) |
| `doc:periodic-review-due-period` | measure | document | not modelled (R2) |
| `doc:replacement-card-issuance` | obligation | document | not modelled (R2) |
| `doc:reporting-institution` | party | document | not modelled (R9) |
| `doc:reporting-institution-contact-details` | attribute | document | not modelled (R4) |
| `doc:reporting-institution-validation-status` | event | document | not modelled (R1) |
| `doc:round-or-structured-transaction-amounts` | attribute | document | not modelled (R6) |
| `doc:single-deal-cap` | measure | document | not modelled (R3) |
| `doc:source-of-funds-verification-requirement` | obligation | document | not modelled (R2) |
| `doc:statement-payment-due-period` | measure | document | not modelled (R3) |
| `doc:suspicion-indicator` | attribute | document | not modelled (R6) |
| `doc:suspicious-activity-category` | attribute | document | not modelled (R1) |
| `doc:suspicious-activity-indicator` | attribute | document | not modelled (R1) |
| `doc:suspicious-transaction-details` | event | document | ReportedTransaction |
| `doc:suspicious-transaction-instrument-involvement` | attribute | document | not modelled (R1) |
| `doc:suspicious-transaction-report` | event | document | SuspiciousTransactionReport |
| `doc:suspicious-transaction-status` | attribute | document | not modelled (R1) |
| `doc:suspicious-transaction-validation-timestamp` | event | document | not modelled (R1) |
| `doc:transaction-blocking` | obligation | document | not modelled (R2) |
| `doc:transaction-instrument-type` | attribute | document | not modelled (R1) |
| `doc:transaction-pattern-deviation` | event | document | not modelled (R6) |
| `doc:transaction-rapid-movement` | event | document | not modelled (R6) |
| `doc:type-of-crime-reported-in-suspicious-transaction` | attribute | document | not modelled (R1) |
| `doc:unauthorized-transaction-dispute` | event | document | not modelled (R2) |
| `doc:unrelated-third-party-transactions` | attribute | document | not modelled (R6) |
| `doc:welcome-pack-posting-event` | event | document | not modelled (R2) |

## Catalog problems that the mapping shows

- `doc:minimum-card-spending-limit` is named "minimum", but FIN-007 3.1 states a maximum ("within SGD 20,000").
- `doc:adverse-media-report`, `doc:enhanced-due-diligence-requirement` and `doc:party-association` link to `Customers.CountryOfOperation` or `Customers.IndustryCode` as `relatedMatch`. Those links carry no meaning.
- `customer_type` links to `Customers.CustomerType` as `relatedMatch`, not `exactMatch`.
- 13 catalog concepts describe the same kind of commitment clause. The ontology has one `Commitment` entity with a `measure` value.
- 12 catalog concepts carry one currency as `unit` (SGD, USD or EUR), including `transaction_amount` (SGD). Amounts occur in five currencies. A currency is a value of each statement, not a unit of the concept.

## Model datasets and fields that no ontology element uses

Every one of the 13 datasets is used. Thirty-eight fields are not mapped. `check_reference.py` prints the list.

- `SourceBatch` on the 11 workbook datasets. It is provenance and a required filter, not a business fact.
- `RMHierarchy.BusinessDate`, `HierarchyID`, `Region`, `StartDate`, `ActiveFlag`. The hierarchy adds level and department to the manager. Region repeats the manager's region.
- `RelationshipManagers.Title` (one value) and `Accounts.ProductCode` (no recorded meaning).
- 20 report-form fields: codes with no supplied code list, address flags, period flag, form dates, counterparty account number, and the R7 fields above.
