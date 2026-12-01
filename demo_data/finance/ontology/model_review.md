# Finance model review against the OSSIE pack practice

Reviewed on 25 November 2026: `../finance.ossie.yaml` (13 datasets, 17 relationships, 10 metrics) and `../semantics_overlay.yaml`, against the OSSIE demo pack (`retail_ontology.yaml`, `web_model.yaml`, `zh_overlay.yaml`, the two mapping documents and the validator logs). Proposed changes are in `model_overlay.proposed.yaml`. Part A is additive. Part B changes an existing definition and needs your approval item by item.

## Answer first

The model is sound on keys, joins and safety text. It is better than the pack on grain and filters: every metric states its grain, required filters and allowed dimensions. It falls short of the pack in five places:

1. No Chinese anywhere. The pack registers the user's language on datasets, fields, metrics and values. (Part A)
2. The model instructions omit facts the planner needs: no customer name, the business-date assumption, no balance, no customer key on report forms. (Part A)
3. Four of six transaction worksheets have no value metric, and five have no count metric. (Part A, 10 new metrics)
4. Ten amount fields are flagged as dimensions. (B5)
5. Three metric definitions need a fix: allowed dimensions for the customer counts (B1), one currency for the large-transaction count (B2), and distinct counting for high-risk customers (B3).

## 1. Descriptions and `ai_context.instructions`

| Finding | Pack practice | Proposal |
| --- | --- | --- |
| Model description is "Authored finance workbook model candidate. Contains metadata only." | The model description says what the model covers. | Left as is. The overlay shape cannot set it; the ontology description covers it. |
| Model instructions cover joins, snapshots, currencies, identity and allegations. They do not say that no customer name exists, that a default business date is an assumption, that no balance exists, or what "corporate customers" means. | `zh_overlay.yaml` states defaults and wording in `model.instructions`. | Part A `model.instructions_append`, English and Chinese. |
| Two STR metrics have placeholder descriptions ("Metric reported_suspicious_transactions."). | Every metric has a business description. | B4. |
| Dataset and field descriptions are full and careful. They state observed values and what a field is not. | Same. | Keep. |

## 2. Synonyms

| Finding | Proposal |
| --- | --- |
| Zero Chinese terms in the model and the overlay. Chinese questions depend on a model rewrite (case E3 in the plan). | Part A: 13 datasets, 35 fields, 10 metrics. The ontology adds concept, relationship and value synonyms in both languages. |
| Five report-form fields have no synonym at all (for example `StartDate`, `CounterpartyName`). | Part A `fields_en`. |
| The overlay concept `customer` lists "counterparty". A report form's counterparty is not a customer. | B6. |
| `Customers.CustomerType` and `STR_AccountEntity.LegalEntityType` share "legal form". | B7. |
| `casa_transaction_count` owns the generic words "number of transactions" and "transaction frequency". | B8, together with the new count metrics. |
| `semantics_overlay.yaml` replaces a synonym list instead of adding to it. | The proposal uses the pack's append shape. T3.1c must append. |

## 3. Primary keys and relationships

- Every dataset declares a primary key. Workbook keys are (SourceBatch, BusinessDate, ID). Form keys are (SourceRevision, position). Nothing to add.
- The pack's model lacked a key field (`ss_ticket_number`). Ours lacks none: every identity the mapping needs is a declared field.
- Transactions join to a customer two ways: directly and through the account. On the local projection both paths give the same customer and currency for all 797 rows (checked 25 November 2026). The ontology keeps both (`Transaction.by_customer`, `Transaction.on_account`).
- `RMHierarchy` has one row per manager per business date on the local projection. The ontology treats level and department as attributes of the manager.
- The STR join by `SourceRevision` is declared derived, with a fan-out warning. Keep.
- No branch dataset exists. Branch is a code only. Nothing to add without a source.
- Cardinality sits in a HELIOS extension, because core OSSIE has no field for it. The ontology states multiplicity instead.

## 4. `dimension` and `is_time`

| Finding | Proposal |
| --- | --- |
| All 10 amount fields carry `dimension: {is_time: false}`: six transaction `Amount` fields, `AmountOriginal`, `AccBalAmount`, `TotalAssetsUnderMgt`, `OutstandingLoans`. In OSSIE a dimension block makes a field groupable. | B5: remove it. |
| Date fields carry `is_time: true`, including `StartDate`, `EndDate`, `OpenDate` and the form dates. Correct. | None. |
| `SourceBatch` and `SourceRevision` are dimensions. They are required filters and must never be displayed. | None. The description already says so. |

## 5. Datatypes

All datatypes fit the values. Y/N flags stay String because they are form codes. `RMHierarchy.Level` is String ("1", "3") and states no order. No change.

## 6. Metrics

**Missing.** Value metrics exist for CASA and credit cards only. A count metric exists for CASA only. Loans, investments, FX and LCs have neither; the competency questions on loans and LCs compute them ad hoc. "How many accounts" has only the Active-filtered metric. Part A adds 10 metrics with the same grain and filters as the existing ones.

**Duplicated meaning.** `customers_on_business_date` and `distinct_customers_in_period` share SQL and concept. They differ by the required date filter (one date or an inclusive range). That is correct; keep both.

**Required grouping and filters.**

- The customer counts allow only `CustomerType` and `IndustryCode`. "How many private banking customers" needs `CustomerSegment`. B1 adds segment, risk rating, branch and country.
- `large_casa_transaction_count` compares with 50000 "in the transaction currency" but does not require one currency. It counts 50000 JPY like 50000 USD. B2 adds the currency filter.
- `high_risk_customers` counts rows, not distinct IDs. It is correct only under the date filter. B3. No customer is rated High in the demo data, so it returns 0.
- `reported_suspicious_transactions` has no required filter. Correct: forms are not snapshots.

**The business-date rule.** Every workbook metric requires one source batch and one business date (`required_filters`). The pack states such rules in the instructions too, because an export to another tool drops vendor extensions. Part A writes the rule and the "Assumed" display into the model instructions.

**Documents ask for a measure the model avoids.** Eight clauses state credit turnover or credit transactions. Checking them needs `DebitCredit = 'CR'` read as a credit. The model says it does not infer that. B9 asks you to decide.

## 7. Fields the ontology mapping needs that the model does not declare

None. Every mapped expression is a declared `Dataset.Field` (`check_reference.py`). The ontology needs three things the model cannot hold, and they stay out of it on purpose:

- a customer name: not supplied, and excluded by design;
- a branch master: not supplied;
- document entities (Document, Commitment, Facility, Allegation): they live in the evidence mapping.

## 8. Keep (better than the pack)

- Grain, `required_filters`, `allowed_dimensions` and `unit` on every metric.
- Observed values with meanings stated as "not recorded in the source" where the source is silent.
- The separation of recorded risk from allegations, and the STR "suspicion, not a finding" text.
- Competency questions with the definitions and joins they need.
