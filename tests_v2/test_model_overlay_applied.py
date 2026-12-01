"""T3.1c: the approved items of both model proposals are in the live models (26 November 2026).

Each test reads the live OSSIE file. The proposal files (`demo_data/*/ontology/model_overlay.proposed.yaml`)
drive the Part A checks, so a proposed term or key that is missing from the model fails here.
"""
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

from semantic_pipeline_v2.core import digest, normalize
from semantic_pipeline_v2.metric_sql import ClarificationNeeded, Filter, MetricPlan, _compile, _model_columns
from test_metric_sql_second_pass import model_defs, metric

ROOT = Path(__file__).resolve().parents[1]
MFG = ROOT / 'demo_data/manufacturing/semantics/manufacturing.ossie.yaml'
FIN = ROOT / 'demo_data/finance/finance.ossie.yaml'
MFG_PROPOSAL = ROOT / 'demo_data/manufacturing/ontology/model_overlay.proposed.yaml'
FIN_PROPOSAL = ROOT / 'demo_data/finance/ontology/model_overlay.proposed.yaml'
FIN_OVERLAY = ROOT / 'demo_data/finance/semantics_overlay.yaml'

_spec = importlib.util.spec_from_file_location('enrich_ossie', ROOT / 'demo_data/enrich_ossie.py')
enrich_ossie = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(enrich_ossie)


def _load(path):
    return yaml.safe_load(path.read_text(encoding='utf-8'))


def _metrics(model):
    return {m['name']: m for m in model['metrics']}


def _fields(model):
    return {f'{d["name"]}.{f["name"]}': f for d in model['datasets'] for f in d['fields']}


def _datasets(model):
    return {d['name']: d for d in model['datasets']}


def _syn(node):
    return (node.get('ai_context') or {}).get('synonyms') or []


def _expr(node):
    return node['expression']['dialects'][0]['expression']


MODELS = {'manufacturing': (MFG, MFG_PROPOSAL), 'finance': (FIN, FIN_PROPOSAL)}


# ---------------------------------------------------------------- Part A, both datasets

@pytest.mark.parametrize('name', MODELS)
def test_part_a_synonyms_are_appended_and_english_terms_kept(name):
    model, proposal = _load(MODELS[name][0]), _load(MODELS[name][1])
    nodes = {'datasets': _datasets(model), 'fields': _fields(model), 'metrics': _metrics(model)}
    sections = [('datasets', 'datasets'), ('fields', 'fields'), ('metrics', 'metrics'), ('fields_en', 'fields')]
    missing = [f'{key}: {term}' for section, kind in sections for key, terms in (proposal.get(section) or {}).items()
               for term in terms if term not in _syn(nodes[kind][key])]
    assert missing == []
    english = {'manufacturing': ('sales_line_revenue', 'revenue'), 'finance': ('active_accounts', 'open accounts')}[name]
    assert english[1] in _syn(nodes['metrics'][english[0]])


@pytest.mark.parametrize('name', MODELS)
def test_part_a_model_instructions_are_appended(name):
    model, proposal = _load(MODELS[name][0]), _load(MODELS[name][1])
    instructions = model['ai_context']['instructions']
    assert proposal['model']['instructions_append'] in instructions
    assert instructions.startswith('Use ')   # the existing text stays first


@pytest.mark.parametrize('name', MODELS)
def test_part_a_new_metrics_exist_with_the_proposed_sql_and_pass_lint(name):
    model, proposal = _load(MODELS[name][0]), _load(MODELS[name][1])
    metrics = _metrics(model)
    for new in proposal['new_metrics']:
        assert new['name'] in metrics, new['name']
        assert _expr(metrics[new['name']]) == new['expression']['dialects'][0]['expression']
        data = enrich_ossie.ext(metrics[new['name']])
        if new.get('required_filters'):
            assert data['required_filters'] == new['required_filters']
    assert enrich_ossie.lint(model) == []


@pytest.mark.parametrize('name', MODELS)
def test_each_chinese_metric_synonym_resolves_to_one_metric(name):
    model, proposal = _load(MODELS[name][0]), _load(MODELS[name][1])
    owners = {}
    for m in model['metrics']:
        for term in _syn(m):
            owners.setdefault(term, set()).add(m['name'])
    for metric_name, terms in proposal['metrics'].items():
        for term in terms:
            assert owners.get(term) == {metric_name}, (term, owners.get(term))


@pytest.mark.parametrize('name', MODELS)
def test_existing_definition_ids_are_kept(name):
    """New definitions get new ids; no id of the 25 November model disappears."""
    raw = MODELS[name][0].read_bytes()
    ids = {r['source_id'] for r in normalize(raw, digest(raw))['records']}
    kept = {'manufacturing': ['metric/production_scrap_rate', 'field/Person_Person/NameStyle',
                              'field/Purchasing_PurchaseOrderDetail/LineTotal', 'metric/sales_line_revenue'],
            'finance': ['metric/high_risk_customers', 'metric/customers_on_business_date', 'field/CASA_Txn/Amount']}[name]
    namespace = _load(MODELS[name][0])['name']
    assert {f'{namespace}/{k}' for k in kept} <= ids


@pytest.mark.parametrize('name', MODELS)
def test_a_measure_field_has_no_dimension_block(name):
    """B5 of both proposals: a dimension block makes a field groupable; an amount is never grouped by."""
    model = _load(MODELS[name][0])
    grouped = [k for k, f in _fields(model).items() if enrich_ossie.ext(f).get('role') == 'measure' and 'dimension' in f]
    assert grouped == []
    bad = json.loads(json.dumps(model))
    field = next(f for f in _fields(bad).values() if enrich_ossie.ext(f).get('role') == 'measure')
    field['dimension'] = {'is_time': False}
    assert any('measure has a dimension block' in e for e in enrich_ossie.lint(bad))


# ---------------------------------------------------------------- Manufacturing

def test_mfg_unique_keys_are_declared_and_import():
    model, proposal = _load(MFG), _load(MFG_PROPOSAL)
    datasets = _datasets(model)
    for name, keys in proposal['unique_keys'].items():
        assert datasets[name].get('unique_keys') == keys, name
    raw = MFG.read_bytes()
    normalize(raw, digest(raw))   # the runtime importer accepts unique keys


def test_normalize_refuses_a_unique_key_on_an_unknown_field():
    model = _load(MFG)
    model['datasets'][0]['unique_keys'] = [['NoSuchField']]
    raw = yaml.safe_dump(model).encode()
    with pytest.raises(ValueError, match='dangling unique key'):
        normalize(raw, digest(raw))


def test_mfg_sales_channel_is_a_derived_field_sql_never_reads():
    field = _fields(_load(MFG))['Sales_SalesOrderHeader.SalesChannel']
    assert _expr(field) == "CASE WHEN OnlineOrderFlag THEN 'online' ELSE 'reseller' END"
    assert {'渠道', '销售渠道', 'channel'} <= set(_syn(field))
    defs = model_defs(MFG)
    assert 'saleschannel' not in _model_columns(defs)['sales_salesorderheader']   # not a physical column
    plan = MetricPlan(metric='sales_order_count', filters=[Filter(field='SalesChannel', value='online')])
    with pytest.raises(ValueError, match='not a column of the model'):
        _compile(metric(defs, 'sales_order_count'), plan, 'manufacturing', defs)


def test_normalize_refuses_a_derived_field_on_another_table_or_with_an_aggregate():
    for expression in ('Sales_Customer.CustomerID', 'SUM(SubTotal)', 'NoSuchColumn + 1'):
        model = _load(MFG)
        header = _datasets(model)['Sales_SalesOrderHeader']
        next(f for f in header['fields'] if f['name'] == 'SalesChannel')['expression']['dialects'][0]['expression'] = expression
        raw = yaml.safe_dump(model, allow_unicode=True).encode()
        with pytest.raises(ValueError, match='unsupported expression'):
            normalize(raw, digest(raw))


def test_mfg_b1_scrap_rate_inlines_both_sums_with_nullif():
    assert _expr(_metrics(_load(MFG))['production_scrap_rate']) == (
        'SUM(Production_WorkOrder.ScrappedQty) / NULLIF(SUM(Production_WorkOrder.OrderQty), 0)')


def test_mfg_b2_b3_b4_colliding_synonyms_are_removed():
    model = _load(MFG)
    metrics, fields = _metrics(model), _fields(model)
    assert 'order volume' not in _syn(metrics['sales_order_count'])
    assert 'order volume' in _syn(metrics['sales_ordered_units'])
    assert 'order value' not in _syn(fields['Purchasing_PurchaseOrderHeader.TotalDue'])
    assert 'rejects' not in _syn(metrics['production_scrapped_units'])


def test_mfg_b6_a_header_date_or_customer_filter_reaches_the_line_metrics_through_one_declared_join():
    """Measured compiler behaviour behind the B6 descriptions (one declared join; the customer table is two)."""
    defs = model_defs(MFG)
    for name in ('sales_line_revenue', 'average_unit_price', 'sales_ordered_units'):
        picked = metric(defs, name)
        for field in ('Sales_SalesOrderHeader.OrderDate', 'Sales_SalesOrderHeader.CustomerID'):
            sql, tables = _compile(picked, MetricPlan(metric=name, filters=[Filter(field=field, value='2013-05-30')]),
                                   'manufacturing', defs)
            assert tables == {'sales_salesorderdetail', 'sales_salesorderheader'}
            assert ' '.join(sql.split()).count('JOIN ') == 1
        two_hops = MetricPlan(metric=name, filters=[Filter(field='Sales_Customer.AccountNumber', value='AW00029641')])
        with pytest.raises(ClarificationNeeded):
            _compile(picked, two_hops, 'manufacturing', defs)                  # metric path: one join only
        _, tables = _compile(picked, two_hops, 'manufacturing', defs, max_hops=3)   # answer path: a declared path
        assert 'sales_customer' in tables
        text = _metrics(_load(MFG))[name]['description']
        assert 'does not support' not in text and 'one declared join' in text, name


def test_mfg_b7_product_scope_is_in_the_description():
    metrics = _metrics(_load(MFG))
    for name in ('production_requested_units', 'production_scrapped_units', 'inventory_units'):
        assert 'Requires a ProductID filter or grouping.' in metrics[name]['description'], name


def test_mfg_b8_name_style_is_boolean():
    assert _fields(_load(MFG))['Person_Person.NameStyle']['datatype'] == 'Boolean'


# ---------------------------------------------------------------- Finance

def test_fin_b1_customer_counts_allow_segment_risk_branch_and_country():
    metrics = _metrics(_load(FIN))
    for name in ('customers_on_business_date', 'distinct_customers_in_period'):
        assert enrich_ossie.ext(metrics[name])['allowed_dimensions'] == [
            'CustomerType', 'IndustryCode', 'CustomerSegment', 'RiskRating', 'BranchCode', 'CountryOfOperation']


def test_fin_b3_high_risk_customers_count_distinct_ids():
    assert _expr(_metrics(_load(FIN))['high_risk_customers']) == (
        "COUNT(DISTINCT CASE WHEN Customers.RiskRating = 'High' THEN Customers.CustomerID END)")


def test_fin_b4_report_metrics_have_business_descriptions():
    metrics = _metrics(_load(FIN))
    for name in ('reported_suspicious_transactions', 'reported_suspicious_transaction_value'):
        text = metrics[name]['description']
        assert not text.startswith('Metric ') and 'suspicion, not a finding' in text and 'no Customer ID' in text


def test_fin_b6_b7_b8_colliding_synonyms_are_removed():
    model, overlay = _load(FIN), _load(FIN_OVERLAY)
    customer = next(c for c in overlay['concepts'] if c['id'] == 'customer')
    assert 'counterparty' not in customer['synonyms']
    assert 'counterparty' not in next(c for c in enrich_ossie.ext(model)['concepts'] if c['id'] == 'customer')['synonyms']
    assert 'legal form' not in _syn(_fields(model)['Customers.CustomerType'])
    casa = _syn(_metrics(model)['casa_transaction_count'])
    assert 'number of transactions' not in casa and 'transaction frequency' not in casa


def test_fin_b2_large_casa_count_needs_one_currency():
    """User, 26 November 2026: the 50000 threshold is in one currency."""
    metrics = _metrics(_load(FIN))
    assert enrich_ossie.ext(metrics['large_casa_transaction_count'])['required_filters'] == {
        'BusinessDate': 'single_value', 'Currency': 'single_value', 'SourceBatch': 'single_value'}
    defs = model_defs(FIN)
    plan = MetricPlan(metric='large_casa_transaction_count', filters=[Filter(field='Currency', value='SGD')])
    sql, _ = _compile(metric(defs, 'large_casa_transaction_count'), plan, 'financial-services', defs)
    assert "casa_txn.currency = 'SGD'" in sql


def test_fin_b9_casa_credit_turnover_reads_cr_as_credit():
    """User, 26 November 2026: CR means credit and DR means debit in this source."""
    model = _load(FIN)
    turnover = _metrics(model)['casa_credit_turnover']
    assert _expr(turnover) == "SUM(CASE WHEN CASA_Txn.DebitCredit = 'CR' THEN CASA_Txn.Amount END)"
    data = enrich_ossie.ext(turnover)
    assert data['required_filters'] == {'BusinessDate': 'single_value', 'Currency': 'single_value', 'SourceBatch': 'single_value'}
    assert {'credit turnover', '贷记流水'} <= set(_syn(turnover))
    field = _fields(model)['CASA_Txn.DebitCredit']
    assert 'does not infer' not in field['description'] and 'CR means credit' in field['description']
    assert enrich_ossie.ext(field)['values'] == {'CR': 'Credit.', 'DR': 'Debit.'}
    raw = FIN.read_bytes()
    assert 'finance_workbook_demo/metric/casa_credit_turnover' in {r['source_id'] for r in normalize(raw, digest(raw))['records']}


def test_fin_every_approval_item_is_applied():
    held = {i['id']: i.get('status', '') for i in _load(FIN_PROPOSAL)['approval_required']}
    assert all(s.startswith('applied 2026-11-26') for s in held.values()), held
