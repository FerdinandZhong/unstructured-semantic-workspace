# Manufacturing model review against the OSSIE pack

Date: 25 November 2026. Review only. On 26 November 2026 task T3.1c applied all items (see the status in `model_overlay.proposed.yaml`).
Compared: `semantics/manufacturing.ossie.yaml` (built from `semantics/semantics_overlay.yaml`) and `semantics/OSSIE_REVIEW.md`, against the pack's `build/model/retail_model.yaml`, `models/web_model.yaml`, `models/zh_overlay.yaml` and its validation and conversion logs.
The concrete proposals are in `model_overlay.proposed.yaml`. Part A is additive. Part B changes existing definitions and needs approval.

## Verdict

Our model is richer than the pack's model in descriptions, roles, units and observed values.
It is weaker in five places: Chinese wording, model instructions, alternate keys, a few synonym collisions, and one metric that references other metrics.
No relationship within the 25-table projection is missing.

## Findings

| # | Topic | Pack practice | Our model | Proposal |
| --- | --- | --- | --- | --- |
| 1 | Model description and instructions | Instructions name the default metric for each common word, the default grouping field, and how to read "last year". | One sentence on identity hygiene and conflicts. | Part A `model.instructions_append`: grouping defaults, period field per area, customer name rule, contract terms only from passages, Chinese defaults. |
| 2 | Dataset descriptions | One line each. | One paragraph each, with grain and counts. | Keep ours. |
| 3 | Synonyms, language | English plus Chinese in the same list, on datasets, fields and metrics. | English only. Chinese questions go through a model rewrite (case E3). | Part A: Chinese synonyms on 19 datasets, 38 fields and all 10 metrics. The field terms reuse the labels the contracts print, such as 规格型号 and 客户编号. Contract-only terms such as 交货期限 stay in the ontology, because no field holds them. |
| 4 | Synonym collisions | Few; each word points to one metric. | "order volume" on two metrics. "order value" on a sales metric and a purchase field. "rejects" on scrap and on purchase rejection. | Part B items B2, B3, B4. Field-to-metric overlaps (for example "scrapped units") are kept: the pack has them too and the metric wins. |
| 5 | Primary and unique keys | `primary_key` plus `unique_keys`. | `primary_key` only. Line tables have composite keys although the line ID alone is unique. | Part A `unique_keys` for 6 datasets, verified unique on the local projection. Keep the composite primary keys: they are the source keys. |
| 6 | Composite keys in conversion | The dbt converter refuses a composite primary key (`convert_dbt.txt`). | Six datasets have composite primary keys. | Not fixable in the model without losing the source key. Record as an export limit for task T3.2. A unique key on the line ID may give converters a single-column entity. |
| 7 | Relationships | Declared joins; ai_context synonyms on joins (Cube drops them). | 34 joins, all many-to-one, one derived join documented. Every key column whose target table is in the projection has a join. 11 key columns point outside the projection (territory, sales person, credit card, currency rate, special offer, state). | No change. Relationship synonyms are low value because converters drop them. Sales person IDs could join to Person_Person, but that exposes person names; left out. |
| 8 | dimension and is_time | Measures carry no dimension block. Time fields set is_time. | 44 DateTime fields set is_time. 8 measures have no dimension block, 21 measures have one. ModifiedDate is flagged as time although it is an audit timestamp. | Part B item B5 removes the block from the 21 measures. ModifiedDate stays; our role `audit` already keeps it out of period filters. |
| 9 | Datatypes | Plain. | Plain and consistent. One mismatch: Person_Person.NameStyle is a bit flag typed String. Three Opaque fields (geography, hierarchy node, document body) are correct. | Part B item B8. |
| 10 | Metrics: missing | Covers the obvious questions of its domain. | No metric for purchase rejection rate, ordering customers or purchase spend. MFG-ZH-06 defines a threshold on rejected / received; questions.md item 7 computes it by hand. Case E5 counts customers ad hoc. | Part A `new_metrics`: purchase_rejection_rate, ordering_customer_count, purchase_line_spend. |
| 11 | Metrics: one referencing another | The pack notes that OSSIE metrics cannot reference each other. | production_scrap_rate = production_scrapped_units / production_requested_units. The description promises NULL on zero; the expression does not guarantee it. | Part B item B1 inlines both sums with NULLIF. |
| 12 | Metrics: required grouping in the description | "requires grouping by item.i_brand" is in the description. | The product scope of three production and inventory metrics lives only in the HELIOS extension `scope_required`. An export loses it. | Part B item B7. |
| 13 | Metric descriptions disagree | - | sales_ordered_units says a date filter reaches the header through the declared join. sales_line_revenue and average_unit_price, on the same line table, say it does not. | Part B item B6. Test the compiler first, then align. |
| 14 | Expressions per dialect | ANSI_SQL only. | ANSI_SQL only. | No change. A second dialect needs a target engine first. |
| 15 | Fields the ontology mapping needs | The pack adds `ss_ticket_number` through `extra_fields` because its mapping needs it. | The mapping needs no missing field. Year and channel are expressions over existing fields. | Part A `extra_fields`: Sales_SalesOrderHeader.SalesChannel, so the value synonyms 线上 and 经销商 attach to a named field. |
| 16 | Validation | Model, ontology and both mappings pass the official validator. | Not run here (task T3.2). | Run the validator on the model, the ontology and the model mapping. The evidence mapping is our extension and will not validate. |

## Why a new overlay shape

Our `semantics_overlay.yaml` is applied by `demo_data/enrich_ossie.py`. It cannot express most of Part A:
- It replaces a synonym list. Adding Chinese terms would mean restating every English term.
- It rejects an unknown metric name, so it cannot add a metric.
- It cannot add a field, a unique key or model instructions.
- It cannot remove a dimension block or change an expression.

So `model_overlay.proposed.yaml` uses the pack's `zh_overlay.yaml` shape (append lists, `extra_fields`) and adds `unique_keys`, `new_metrics` and `approval_required`.
Applying it needs either a small extension of `enrich_ossie.py` or hand edits by the controller. That choice is the user's.

## Approval list (Part B)

| Item | Changes | SQL of an existing metric? |
| --- | --- | --- |
| B1 | production_scrap_rate expression | Yes |
| B2 | sales_order_count loses synonym "order volume" | No |
| B3 | Purchasing_PurchaseOrderHeader.TotalDue loses synonym "order value" | No |
| B4 | production_scrapped_units loses synonym "rejects" | No |
| B5 | 21 measure fields lose their dimension block | No, but the groupable field set changes |
| B6 | Two metric descriptions aligned after a compiler test | No |
| B7 | Three metric descriptions state the product scope | No |
| B8 | Person_Person.NameStyle datatype to Boolean | No |

Each Part A item adds a new name only. New metrics and the new field get new definition ids, so the catalog links and the benchmark keys are unaffected until a person approves them.
