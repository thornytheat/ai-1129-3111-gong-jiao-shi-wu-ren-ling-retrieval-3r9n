"""同批失物登记单的取件建议。

把一批登记单放进同一份柜存快照，各自检索后统一编排：

* 每张登记单最多建议一件物品，每件物品最多建议给一张登记单；
* 先用手上的截位内候选（``ordered``）``先办``，按顺位、得分、编号定序；
* 截位内候选被同批其他登记单占用时，才用截位外的合格候选（``alternatives``）``补位``；
* 补位若与本单更高顺位的候选共用公开线索，改派可能让人领错，宁可 ``暂缓``；
* 柜存更新后，先前建议的物品已离柜，相关安排标记失效并整批重算；
* 登记单按编号定序处理，换一个登记顺序，建议单保持一致。
"""

from collections import defaultdict
from hashlib import blake2b
from json import dumps

from ..claim_intake.parsing import instant
from ..claim_intake.service import parse
from ..claim_confidence.service import select
from ..custody_check.service import assess
from ..found_item_register.service import snapshot
from ..route_proximity.service import retrieve
from .contracts import (ALL_TAKEN, FILL_RISK, NO_OPTION, STATUS_DEFER,
                        STATUS_FILL, STATUS_PRIMARY, Contest, PickupOption,
                        PickupPlan, PlanEntry)
from .rules import adjudicate, shared_clue_sets

MAX_FORMS = 60


def build_plan(forms, events, as_of, previous=None):
    """对同一批登记单出一张取件建议单。

    ``forms`` 为 ``{'key','label','request'}`` 列表，``events`` 为柜存记录，
    ``as_of`` 为整批共用的接单时刻，``previous`` 为上一份建议单（可选），
    用于在柜存更新后比对离柜、标记失效并重算。
    """
    moment = _moment(as_of)
    stamp = moment.isoformat()
    normalized = _normalize(forms)
    view = snapshot(events, moment)
    held = {row.key for row in view.rows if row.business_row()['custody'] == 'held'}

    invalidated = _invalidated(previous, held)

    prefs = {}
    labels = {}
    for key, label, payload in normalized:
        request = parse({**payload, 'as_of': stamp})
        prefs[key] = _options(key, request, view)
        labels[key] = label

    assigned, taken, blocked, feasible = adjudicate(prefs)
    entries = tuple(_entry(key, labels[key], prefs[key], assigned, blocked)
                    for key in sorted(prefs))
    contests = _contests(feasible, assigned)
    counts = _counts(entries, taken, contests)
    plan = PickupPlan(entries, contests, invalidated, counts, stamp, view.stamp,
                      _fingerprint(entries, contests, invalidated, stamp, view.stamp),
                      recomputed=bool(invalidated))
    plan.verify()
    return plan


def _moment(as_of):
    if isinstance(as_of, str):
        return instant(as_of)
    if getattr(as_of, 'utcoffset', None) is None or as_of.utcoffset() is None:
        raise ValueError('接单时间必须含时区')
    return as_of


def _normalize(forms):
    if not isinstance(forms, (list, tuple)):
        raise ValueError('同批登记单应为列表')
    if len(forms) > MAX_FORMS:
        raise ValueError(f'同批最多 {MAX_FORMS} 张登记单')
    rows = []
    seen = set()
    for entry in forms:
        if not isinstance(entry, dict):
            raise ValueError('登记单应为对象')
        key = entry.get('key')
        if not isinstance(key, str) or not key.strip():
            raise ValueError('登记单缺少编号')
        if key in seen:
            raise ValueError('登记单编号冲突 ' + key)
        seen.add(key)
        request = entry.get('request')
        if not isinstance(request, dict):
            raise ValueError('登记单缺少查询条件 ' + key)
        label = entry.get('label', key)
        if not isinstance(label, str):
            raise ValueError('登记单标签无效 ' + key)
        rows.append((key, label, request))
    return sorted(rows, key=lambda row: row[0])


def _options(key, request, view):
    selection = select(request, assess(request, view, retrieve(request, view)))
    ranked = [(match, 'ordered') for match in selection.ordered]
    ranked += [(match, 'alternative') for match in selection.alternatives]
    options = []
    for rank, (match, source) in enumerate(ranked, 1):
        evidence = match.evidence
        options.append(PickupOption(key, match.key, match.title, match.group,
                                    evidence.get('custody_desk'), evidence.get('public_shelf'),
                                    match.score, rank, source,
                                    frozenset(evidence.get('matching_marks', ()))))
    return options


def _invalidated(previous, held):
    if previous is None:
        return ()
    if isinstance(previous, PickupPlan):
        rows = [entry.as_receipt() for entry in previous.entries]
    elif isinstance(previous, dict):
        rows = previous.get('entries', ())
        if not isinstance(rows, (list, tuple)):
            raise ValueError('上一份建议单条目无法识别')
    else:
        raise ValueError('上一份建议单格式无法识别')
    stale = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('上一份建议单条目无法识别')
        item = row.get('item')
        if item and item not in held:
            stale.append({'form': row.get('form'), 'item': item, 'title': row.get('title'),
                          'reason': '已离柜'})
    return tuple(sorted(stale, key=lambda row: (str(row['form']), str(row['item']))))


def _entry(key, label, options, assigned, blocked):
    option = assigned.get(key)
    if option is not None:
        status = STATUS_PRIMARY if option.source == 'ordered' else STATUS_FILL
        return PlanEntry(key, label, status, item=option.item, title=option.title, group=option.group,
                         desk=option.desk, shelf=option.shelf, preference_rank=option.rank,
                         source=option.source, score=option.score, reassigned=option.reassigned)
    if not options:
        return PlanEntry(key, label, STATUS_DEFER, reason=NO_OPTION)
    clues = shared_clue_sets(blocked, key)
    if clues:
        return PlanEntry(key, label, STATUS_DEFER, reason=FILL_RISK, shared_clues=clues)
    return PlanEntry(key, label, STATUS_DEFER, reason=ALL_TAKEN)


def _contests(feasible, assigned):
    rank = {(option.form, option.item): option.rank for options in feasible.values() for option in options}
    wanters = defaultdict(set)
    titles = {}
    for form, options in feasible.items():
        for option in options:
            wanters[option.item].add(form)
            titles.setdefault(option.item, option.title)

    def outcome_rank(form):
        option = assigned.get(form)
        return option.rank if option is not None else float('inf')

    winner = {option.item: form for form, option in assigned.items()}
    contests = []
    for item in sorted(wanters):
        forms = wanters[item]
        holder = winner.get(item)
        if holder is None:
            continue
        losers = tuple(sorted(form for form in forms
                              if form != holder and outcome_rank(form) > rank[(form, item)]))
        if not losers:
            continue
        contests.append(Contest(item, titles[item], holder, losers, assigned[holder].score))
    return tuple(contests)


def _counts(entries, taken, contests):
    statuses = [entry.status for entry in entries]
    return {'forms': len(entries), 'primary': statuses.count(STATUS_PRIMARY),
            'fill': statuses.count(STATUS_FILL), 'deferred': statuses.count(STATUS_DEFER),
            'assigned_items': len(taken), 'contested_items': len(contests)}


def _fingerprint(entries, contests, invalidated, as_of, stamp):
    payload = {'as_of': as_of, 'stamp': stamp,
               'entries': [entry.as_receipt() for entry in entries],
               'contests': [contest.as_receipt() for contest in contests],
               'invalidated': [dict(row) for row in invalidated]}
    serial = dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return blake2b(serial.encode(), digest_size=8).hexdigest()
