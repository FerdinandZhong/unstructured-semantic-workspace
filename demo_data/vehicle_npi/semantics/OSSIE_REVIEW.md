# Ossie review sheet: vehicle_npi

Generated from the live model. Edit the overlay file, not this sheet.

## Subject areas

| Subject area | Description | Datasets |
| --- | --- | --- |
| Programs, requirements and design | What a battery-pack program must meet and how the design answers it. Covers programs, requirements and design specifications. | program, requirement, design_spec |
| Parts and suppliers | Which parts realise a design specification, who supplies them and at what recorded unit cost. Covers bill-of-materials items and suppliers. | bom_item, supplier |
| Verification and design risk | How each requirement is verified, what the synthetic bench measured, and the seeded design-risk signal. Covers test plans, test results and design-risk scores. | test_plan, test_result, design_risk_score |
| Published reference measurements | Rows transcribed from a published external cell study (CC BY 3.0). They concern other cells and never change an Atlas result. | reference_experiment |

## Concepts

| Concept | Definition | Synonyms | Broader |
| --- | --- | --- | --- |
| Program (`program`) | A battery-pack development program that requirements, specifications, parts and tests belong to. | project, battery pack program, 项目, 專案 |  |
| Requirement (`requirement`) | An engineering requirement with a target value and unit that the program design must meet. | engineering requirement, target, 需求, 要求 |  |
| Design specification (`design_spec`) | A specified design value that answers one requirement, for one cell chemistry and version. | design, design specification, 设计规格, 設計規格 |  |
| Part (`part`) | A bill-of-materials item that realises a design specification, with a quantity and a unit cost. | BOM item, component, part number, 零件, 物料 |  |
| Supplier (`supplier`) | A company that supplies parts, with a region and a quality rating on a 1 to 5 scale. | vendor, supplier code, 供应商, 供應商 |  |
| Test plan (`test_plan`) | A planned verification test of one requirement, with its method, standard, pass criteria and target. | DVP&R, verification test, 测试计划, 測試計畫 |  |
| Test result (`test_result`) | A bench result of one planned test, with a measured value and a verdict computed by a fixed rule. | bench result, verdict, 测试结果, 測試結果 |  |
| Design risk (`risk_score`) | A seeded model score between 0 and 1 that ranks design items by risk. It is not a failure probability. | design risk, risk score, 風險分數 |  |
| Reference measurement (`reference_measurement`) | A published external measurement of other cells. It never validates or replaces an Atlas result. | published experiment, reference experiment, 参考测量, 參考量測 |  |

## Metrics

| Metric | Label | Expression | Unit | Grain | Time field | Concept | Description | Synonyms | Example questions |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `requirement_count` | Requirement count | `COUNT(DISTINCT requirement.req_id)` | requirements | program | none recorded | requirement | Number of requirements of the selected program. | number of requirements, requirements, 需求数量 | How many requirements does the program have? |
| `test_measured_value` | Measured test value | `SUM(test_result.measured_value)` | test unit | one test result | run_at | test_result | Measured value of the selected test result. Sum over exactly one result row. | bench measurement, measured value, 实测值 | What did the bench measure for this test? |
| `test_target_value` | Planned test target | `SUM(test_plan.target_value)` | test unit | one test plan | none recorded | test_plan | Target value of the selected planned test. Sum over exactly one plan row. | planned target, test target, 测试目标值 | What is the target of this planned test? |
| `bench_measured_to_target` | Bench measured to target ratio | `test_measured_value / test_target_value` | ratio | one test result | run_at | test_result | Measured value divided by target value for one test. The synthetic bench margin is this ratio minus 1. Compare only within the same test and unit. | bench margin, thermal margin, 熱餘量, 热余量 | What is the bench margin of this test? |
| `marginal_or_failed_tests` | Marginal or failed tests | `COUNT(DISTINCT CASE WHEN test_result.verdict IN ('MARGINAL', 'FAIL') THEN test_result.result_id END)` | test results | program | run_at | test_result | Number of bench results whose verdict is MARGINAL or FAIL. | flagged tests, marginal or failing results, 臨界或不通過 | Which requirements have a MARGINAL or FAIL test result? |
| `max_design_risk` | Maximum design risk | `MAX(design_risk_score.risk_prob)` | score 0-1 | program | none recorded | risk_score | Highest seeded design-risk score of the selected program. A demo ranking signal, not a failure probability. | highest risk score, risk score, 風險分數 | What is the highest design risk of the program? |
| `published_peak_temperature` | Published peak cell temperature | `MAX(reference_experiment.peak_cell_temperature_c)` | degC | one external experiment | none recorded | reference_measurement | Published absolute peak cell temperature of the selected experiment. Not a thermal safety margin or a pack acceptance threshold. | published peak temperature, peak temperature, 峰值温度 | What peak temperature did the published study report for this experiment? |

## Program (`program`)

A synthetic battery-pack development program. One row per program revision.

Synonyms: project, program, 專案, 项目. Primary key: program_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `program_id` | Program ID | identifier | program |  | Unique key of one program revision, the key that every other table refers to. | program key, project ID |  |
| `name` | Program name | attribute |  |  | Display name of the program, as shown to engineers. |  |  |
| `vehicle_platform` | Vehicle platform | dimension |  |  | Vehicle platform the battery pack is designed for. | platform, vehicle program, 车辆平台 |  |
| `stage` | Stage | dimension |  |  | Current development stage of the program, such as a gate review. | phase, development stage, 阶段 |  |
| `gate_status` | Gate status | dimension |  |  | Recorded gate status of the program. Only an engineer changes it, never the model. | gate decision, gate state, 关口状态 |  |

## Requirement (`requirement`)

An engineering requirement of a program, with a target value and a unit. One row per requirement.

Synonyms: requirement, engineering requirement, 需求, 要求. Primary key: req_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `req_id` | Requirement ID | identifier | requirement |  | Unique key of one requirement. Design specifications and test plans refer to it. | requirement key, requirement number |  |
| `program_id` | Program | identifier | program |  | Program that the requirement belongs to, the same key as in the program table. |  |  |
| `category` | Category | dimension |  |  | Requirement category, for example thermal, range or mass. | requirement type, requirement category, 类别 |  |
| `text` | Requirement text | attribute |  |  | The requirement statement as it was written by the engineers. |  |  |
| `target_value` | Target value | measure |  | requirement unit | Target that the design must meet, stated in the requirement unit. | requirement target, target, 目标值 |  |
| `unit` | Requirement unit | attribute |  |  | Unit of the requirement target. Preserve it; never convert implicitly. |  |  |
| `priority` | Priority | dimension |  |  | Priority of the requirement, where P1 is the highest. | requirement priority, 优先级 |  |
| `status` | Approval status | dimension |  |  | Approval status of the requirement in the program. | requirement status, approval state, 状态 |  |

## Design specification (`design_spec`)

A design specification that answers one requirement. One row per specified design parameter.

Synonyms: design, design specification, 設計規格, 设计规格. Primary key: spec_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `spec_id` | Specification ID | identifier | design_spec |  | Unique key of one design specification. Bill-of-materials items refer to it. | spec key, specification number |  |
| `program_id` | Program | identifier | program |  | Program that the design specification belongs to. |  |  |
| `req_id` | Requirement | identifier | requirement |  | Requirement that the design specification answers. |  |  |
| `parameter` | Design parameter | dimension |  |  | Name of the specified design parameter, for example a cell temperature margin. | specified parameter, parameter name, 设计参数 |  |
| `value` | Design value | measure |  | specification unit | Specified design value, stated in the specification unit. | specified value, design target, 设计值 |  |
| `unit` | Specification unit | attribute |  |  | Unit of the specified design value. Preserve it; never convert implicitly. |  |  |
| `cell_chemistry` | Cell chemistry | dimension |  |  | Cell chemistry that the specification assumes, for example a nickel-manganese-cobalt type. | chemistry, cell type, 电芯化学体系 |  |
| `version` | Specification version | attribute |  |  | Version of the design specification. | spec version, revision, 版本 |  |

## Bill-of-materials item (`bom_item`)

One part line of the pack bill of materials. One row per part and design specification.

Synonyms: part, BOM, BOM item, 零件, 物料. Primary key: part_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `part_id` | Part ID | identifier | part |  | Unique key of one bill-of-materials item, written as a part number. | part number, component number, BOM item ID, 零件号 |  |
| `program_id` | Program | identifier | program |  | Program whose bill of materials holds the item. |  |  |
| `spec_id` | Specification | identifier | design_spec |  | Design specification that the part realises. |  |  |
| `name` | Part name | attribute |  |  | Display name of the part, as listed in the bill of materials. | part description, component name, 零件名称 |  |
| `supplier_id` | Supplier | identifier | supplier |  | Supplier of the part, the same key as in the supplier table. |  |  |
| `qty` | Quantity per pack | measure |  | each | Number of units of the part used in one battery pack. | quantity, usage per pack, 数量 |  |
| `unit_cost` | Unit cost | measure |  | currency | Recorded cost of one unit of the part, in the currency of the source. | unit price, price, cost per unit, 单价 |  |
| `mass_kg` | Part mass | measure |  | kg | Mass of one unit of the part, in kilograms. | weight, unit mass, 质量 |  |

## Supplier (`supplier`)

A supplier of battery-pack parts. One row per supplier.

Synonyms: vendor, supplier, 供應商, 供应商. Primary key: supplier_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `supplier_id` | Supplier ID | identifier | supplier |  | Unique key of one supplier, written as a supplier code. Parts refer to it. | supplier code, vendor ID, 供应商代码 |  |
| `name` | Supplier name | attribute |  |  | Display name of the supplier company. | vendor name, company name, 供应商名称 |  |
| `region` | Supplier region | dimension |  |  | Region in which the supplier is based. | country, location, 地区 |  |
| `quality_rating` | Quality rating | measure |  | rating 1-5 | Quality rating of the supplier on a scale from 1 to 5. | supplier rating, quality score, 质量评级 |  |

## Test plan (`test_plan`)

A planned verification test of one requirement. One row per planned test.

Synonyms: test plan, DVP&R, verification test, 測試計畫, 测试计划. Primary key: test_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `test_id` | Test ID | identifier | test_plan |  | Unique key of one planned test. Bench results refer to it. | test key, test number |  |
| `program_id` | Program | identifier | program |  | Program whose requirement the test verifies. |  |  |
| `req_id` | Requirement | identifier | requirement |  | Requirement that the planned test verifies. |  |  |
| `method` | Test method | dimension |  |  | Method of the planned test, for example a thermal bench test. | test type, verification method, 测试方法 |  |
| `standard` | Standard | attribute |  |  | Standard that the test method follows. | test standard, norm, 标准 |  |
| `pass_criteria` | Pass criteria | attribute |  |  | Rule that a result must satisfy for the test to pass, for example a minimum margin. | acceptance criteria, pass rule, 通过准则 |  |
| `target_value` | Test target value | measure |  | test unit | Target value of the planned test, stated in the test unit. | test target, planned target, 测试目标值 |  |
| `unit` | Test unit | attribute |  |  | Unit of the test target and of the measured value. |  |  |

## Test result (`test_result`)

A synthetic bench result of one planned test. One row per recorded run.

Synonyms: bench result, test result, 測試結果, 测试结果. Primary key: result_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `result_id` | Result ID | identifier | test_result |  | Unique key of one bench result. | result key, result number |  |
| `test_id` | Test | identifier | test_plan |  | Planned test that the bench result belongs to. |  |  |
| `program_id` | Program | identifier | program |  | Program whose test produced the result. |  |  |
| `measured_value` | Measured value | measure |  | test unit | Value measured on the bench, stated in the test unit. | bench value, measurement, 实测值 |  |
| `verdict` | Verdict | dimension |  |  | Verdict computed by the bench rule from the measured value. The model never decides it. | outcome, pass or fail, result verdict, 判定, 結論 | PASS, MARGINAL, FAIL |
| `run_at` | Run time | time |  |  | Time at which the bench run was recorded. | run date, test date, 运行时间 |  |

## Design risk score (`design_risk_score`)

A seeded design-risk score for a requirement or a design specification. One row per scored item.

Synonyms: design risk, risk score, 設計風險. Primary key: id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `id` | Score ID | identifier | risk_score |  | Surrogate key of one design-risk score row. It has no business meaning. |  |  |
| `program_id` | Program | identifier | program |  | Program whose design item was scored. |  |  |
| `entity_type` | Scored item type | dimension |  |  | Kind of the scored item, either a requirement or a design specification. | item type, scored entity type, 评分对象类型 |  |
| `entity_id` | Scored item | attribute |  |  | Key of the scored item. Its table depends on the scored item type. |  |  |
| `risk_prob` | Risk score | measure | risk_score | score 0-1 | Seeded score between 0 and 1. A ranking signal, not a probability of failure. | risk, design risk score, 風險分數 |  |
| `risk_band` | Risk band | dimension |  |  | Band derived from the risk score: low, medium or high. | risk level, risk category, 风险等级 | LOW, MEDIUM, HIGH |
| `model_version` | Scoring model version | attribute |  |  | Version of the seeded scoring model that produced the score. |  |  |

## Reference experiment (`reference_experiment`)

A published, source-verified experiment row from an external cell study (CC BY 3.0). Real data about other cells, not synthetic and not an Atlas result. One row per experiment.

Synonyms: published experiment, reference experiment, 参考测量, 參考量測. Primary key: source_id, experiment_id.

| Field | Label | Role | Concept | Unit | Description | Synonyms | Values |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `source_id` | Source ID | identifier | reference_measurement |  | Identifier of the published study that the experiment row comes from. | study ID, publication ID, 文献编号 |  |
| `experiment_id` | Experiment number | identifier |  |  | Number of the experiment within the table of the published study. | experiment, run number, 实验编号 |  |
| `method` | Experiment method | dimension |  |  | Heating or abuse method of the published experiment, for example a heat ramp. | experiment type, heating method, 实验方法 |  |
| `chemistry` | Experiment cell chemistry | dimension |  |  | Cell chemistry of the published experiment, from the study's cell table. | cell type, chemistry, 电芯化学体系 |  |
| `peak_cell_temperature_c` | Peak cell temperature | measure |  | degC | Published absolute peak cell temperature, in degrees Celsius. Not a margin. | peak temperature, maximum cell temperature, 峰值温度 |  |
| `total_gas_mol` | Total gas released | measure |  | mol | Published total gas released by the cell, in moles. | gas amount, vented gas, 排气量 |  |
| `locator` | Source locator | attribute |  |  | Table and row of the published study that the values were transcribed from. |  |  |

## Competency questions

| Question | Definitions | Joins |
| --- | --- | --- |
| Why does Atlas thermal risk need attention? | max_design_risk, bench_measured_to_target, test_result.verdict, requirement.target_value | design_spec_to_requirement, test_plan_to_requirement, test_result_to_test_plan, requirement_to_program, design_risk_score_to_program |
| Which requirements have a MARGINAL or FAIL test result? | marginal_or_failed_tests, requirement.req_id | test_plan_to_requirement, test_result_to_test_plan |
| What do published tests show about thermal response and venting? | published_peak_temperature, reference_experiment.total_gas_mol |  |
