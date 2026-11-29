from copy import deepcopy

import pytest

from transitclaim.flow import pickup_batch
from transitclaim.pickup_plan.service import build_plan
from transitclaim.settings import read_json, source_records


def item(key, stop, marks, custody='held', line='T1', kind='箱', color='黑'):
    return {'id': key, 'revision': 1, 'published_at': '2026-11-20T08:00:00+08:00',
            'effective_from': '2026-11-20T08:00:00+08:00', 'effective_to': None, 'status': 'live',
            'title': f'{line}·{key}', 'index_text': ' '.join([kind, color, *marks]), 'group': 'G1',
            'facts': {'line': line, 'stop': stop, 'found': 600, 'kind': kind, 'color': color,
                      'marks': marks, 'custody': custody, 'desk': 'G1', 'shelf': 'A-' + key}}


def form(key, marks, stop=9, top_k=1, kind='箱', color='黑', line='T1', lost=590):
    return {'key': key, 'label': key,
            'request': {'text': '箱', 'top_k': top_k, 'as_of': '2026-11-29T11:00:00+08:00',
                        'criteria': {'line': line, 'stop': stop, 'lost': lost,
                                     'kind': kind, 'color': color, 'marks': marks}}}


def plan(forms, events, previous=None):
    return build_plan(forms, events, '2026-11-29T11:00:00+08:00', previous=previous)


def entries(receipt):
    return {entry['form']: entry for entry in receipt['entries']}


def test_sample_batch_serves_each_form_once():
    receipt = pickup_batch(read_json('sample_data/同批取件登记.json'), source_records()).as_receipt()
    assigned = [entry for entry in receipt['entries'] if entry['item']]
    assert len({entry['form'] for entry in assigned}) == len(assigned)
    assert len({entry['item'] for entry in assigned}) == len(assigned)
    assert entries(receipt)['primary']['item'] == 'C-6'
    assert entries(receipt)['secondary']['item'] == 'C-47'


def test_one_item_never_recommended_to_two_forms():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子'])]
    receipt = plan([form('X', ['贴纸']), form('Y', ['贴纸'])], events).as_receipt()
    items = [entry['item'] for entry in receipt['entries'] if entry['item']]
    assert len(items) == len(set(items))


def test_out_of_cutoff_candidate_fills_an_occupied_slot():
    # Y 的截位内候选只有 A1，被 X 占后，用截位外的 A2 补位，多办一单。
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子'])]
    receipt = plan([form('X', ['贴纸']), form('Y', ['贴纸', '轮子'])], events).as_receipt()
    result = entries(receipt)
    assert result['X']['status'] == '先办'
    assert result['Y']['status'] == '补位'
    assert result['Y']['source'] == 'alternative'
    assert result['Y']['reassigned'] is True


def test_shared_clue_blocks_risky_reassignment():
    # A2 与 Y 更高顺位候选共用「贴纸」，改派可能领错，只暂缓不补位。
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['贴纸'])]
    receipt = plan([form('X', ['贴纸']), form('Y', ['贴纸'])], events).as_receipt()
    result = entries(receipt)
    assert result['X']['status'] == '先办'
    assert result['Y']['status'] == '暂缓'
    assert result['Y']['item'] is None
    assert result['Y']['reason'] == '共用线索，改派可能领错'
    assert '贴纸' in result['Y']['shared_clues']


def test_contest_records_winner_and_losers():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['贴纸'])]
    receipt = plan([form('X', ['贴纸']), form('Y', ['贴纸'])], events).as_receipt()
    assert len(receipt['contests']) == 1
    contest = receipt['contests'][0]
    assert contest['item'] == 'A1'
    assert contest['winner'] == 'X'
    assert contest['losers'] == ['Y']


def test_reordering_forms_yields_identical_plan():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子']), item('A3', 12, ['标志'])]
    forms = [form('X', ['贴纸']), form('Y', ['贴纸', '轮子']), form('Z', ['标志'])]
    forward = plan(forms, events).as_receipt()
    backward = plan(list(reversed(forms)), events).as_receipt()
    assert forward == backward


def test_repeated_equal_input_is_byte_stable():
    events = source_records()
    forms = read_json('sample_data/同批取件登记.json')['forms']
    first = plan(forms, events).as_receipt()
    second = plan(deepcopy(forms), deepcopy(events)).as_receipt()
    assert first == second


def test_item_leaving_custody_invalidates_and_recomputes():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子'])]
    forms = [form('X', ['贴纸']), form('Y', ['轮子'])]
    before = plan(forms, events)
    assert entries(before.as_receipt())['X']['item'] == 'A1'
    after = plan(forms, [item('A1', 10, ['贴纸'], custody='claimed'), item('A2', 11, ['轮子'])],
                 previous=before)
    receipt = after.as_receipt()
    assert receipt['recomputed'] is True
    assert receipt['invalidated'] == [{'form': 'X', 'item': 'A1',
                                       'title': 'T1·A1', 'reason': '已离柜'}]
    assert entries(receipt)['X']['status'] == '暂缓'


def test_plan_without_stale_items_is_not_flagged_recomputed():
    events = [item('A1', 10, ['贴纸'])]
    forms = [form('X', ['贴纸'])]
    before = plan(forms, events)
    after = plan(forms, events, previous=before).as_receipt()
    assert after['recomputed'] is False
    assert after['invalidated'] == []


def test_defer_without_any_candidate_is_explained():
    events = source_records()
    payload = {'as_of': '2026-11-29T11:00:00+08:00',
               'forms': read_json('sample_data/同批取件登记.json')['forms']}
    receipt = pickup_batch(payload, events).as_receipt()
    assert entries(receipt)['exception']['reason'] == '无可用候选'


def test_duplicate_form_keys_are_rejected():
    with pytest.raises(ValueError, match='编号冲突'):
        plan([form('X', ['贴纸']), form('X', ['轮子'])], [item('A1', 10, ['贴纸'])])


def test_missing_shared_as_of_is_rejected():
    first = form('X', ['贴纸'])
    second = form('Y', ['贴纸'])
    second['request']['as_of'] = '2026-11-29T12:00:00+08:00'
    with pytest.raises(ValueError, match='同一个接单时刻'):
        pickup_batch({'forms': [first, second]})


def test_plan_counts_are_consistent():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子'])]
    forms = [form('X', ['贴纸']), form('Y', ['贴纸', '轮子']), form('Z', ['标志'])]
    receipt = plan(forms, events).as_receipt()
    counts = receipt['counts']
    assert counts['forms'] == len(receipt['entries']) == 3
    assert counts['primary'] + counts['fill'] + counts['deferred'] == counts['forms']
    assert counts['assigned_items'] == len([e for e in receipt['entries'] if e['item']])


def test_maximizes_forms_served_with_augmenting_paths():
    # X 只想要 A1；Y 只想要 A1；Z 只要 A2。三个物品边很少，仍应尽量多办。
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子']), item('A3', 12, ['标志'])]
    forms = [form('X', ['贴纸']), form('Y', ['贴纸', '轮子']), form('Z', ['标志'])]
    receipt = plan(forms, events).as_receipt()
    assigned = [entry for entry in receipt['entries'] if entry['item']]
    assert {entry['form'] for entry in assigned} == {'X', 'Y', 'Z'}
    result = entries(receipt)
    assert result['X']['item'] == 'A1'
    assert result['Y']['item'] == 'A2'


def test_primary_preferred_over_fill_regardless_of_rank_gap():
    # A2 在 Y 的截位内排第 3；A1 在 Y 的截位外。办单量相同时 Y 必须先办 A2。
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子']),
              item('A3', 12, ['标志']), item('A4', 13, ['拉链'])]
    forms = [form('X', ['贴纸']), form('Y', ['贴纸', '轮子', '标志', '拉链'], top_k=3)]
    receipt = plan(forms, events).as_receipt()
    assert entries(receipt)['Y']['source'] == 'ordered'


def test_single_form_with_no_ledger_defers():
    receipt = plan([form('X', ['贴纸'])], []).as_receipt()
    only = entries(receipt)['X']
    assert only['status'] == '暂缓'
    assert only['reason'] == '无可用候选'


def test_invalidation_accepts_previous_receipt_dict():
    events = [item('A1', 10, ['贴纸'])]
    forms = [form('X', ['贴纸'])]
    first = plan(forms, events).as_receipt()
    second = plan(forms, events, previous=first).as_receipt()
    assert second['recomputed'] is False
    assert second['invalidated'] == []


def test_plan_verifies_single_item_per_form_and_per_item():
    events = [item('A1', 10, ['贴纸']), item('A2', 11, ['轮子']), item('A3', 12, ['标志'])]
    forms = [form('X', ['贴纸', '轮子'], top_k=2), form('Y', ['轮子', '标志'], top_k=2)]
    receipt = plan(forms, events).as_receipt()
    items = [entry['item'] for entry in receipt['entries'] if entry['item']]
    assert len(items) == len(set(items))
    assert all(entry['form'] in {'X', 'Y'} for entry in receipt['entries'])


def test_recomputed_flag_matches_invalidated_presence():
    events = [item('A1', 10, ['贴纸'])]
    forms = [form('X', ['贴纸'])]
    before = plan(forms, events)
    gone = plan(forms, [item('A1', 10, ['贴纸'], custody='transferred')], previous=before).as_receipt()
    assert bool(gone['invalidated']) is gone['recomputed'] is True
