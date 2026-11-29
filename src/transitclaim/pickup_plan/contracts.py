from dataclasses import dataclass
from typing import Any

STATUS_PRIMARY = '先办'
STATUS_FILL = '补位'
STATUS_DEFER = '暂缓'

SOURCE_ORDERED = 'ordered'
SOURCE_ALTERNATIVE = 'alternative'

FILL_RISK = '共用线索，改派可能领错'
NO_OPTION = '无可用候选'
ALL_TAKEN = '候选均已被同批登记单占用'


@dataclass(frozen=True, slots=True)
class PickupOption:
    """一张登记单对某件在柜物品的取件意愿。"""

    form: str
    item: str
    title: str
    group: str
    desk: str
    shelf: str
    score: float
    rank: int
    source: str
    matching_marks: frozenset[str]

    @property
    def reassigned(self):
        return self.source == SOURCE_ALTERNATIVE


@dataclass(frozen=True, slots=True)
class PlanEntry:
    form: str
    label: str
    status: str
    item: str | None = None
    title: str | None = None
    group: str | None = None
    desk: str | None = None
    shelf: str | None = None
    preference_rank: int | None = None
    source: str | None = None
    score: float | None = None
    reassigned: bool = False
    shared_clues: tuple[str, ...] = ()
    reason: str | None = None

    def as_receipt(self):
        return {'form': self.form, 'label': self.label, 'status': self.status, 'item': self.item,
                'title': self.title, 'group': self.group, 'desk': self.desk, 'shelf': self.shelf,
                'preference_rank': self.preference_rank, 'source': self.source,
                'score': round(self.score, 6) if self.score is not None else None,
                'reassigned': self.reassigned, 'shared_clues': list(self.shared_clues),
                'reason': self.reason}


@dataclass(frozen=True, slots=True)
class Contest:
    item: str
    title: str
    winner: str | None
    losers: tuple[str, ...]
    deciding_score: float | None

    def as_receipt(self):
        return {'item': self.item, 'title': self.title, 'winner': self.winner, 'losers': list(self.losers),
                'deciding_score': round(self.deciding_score, 6) if self.deciding_score is not None else None}


@dataclass(frozen=True, slots=True)
class PickupPlan:
    entries: tuple[PlanEntry, ...]
    contests: tuple[Contest, ...]
    invalidated: tuple[dict[str, Any], ...]
    counts: dict[str, int]
    as_of: str
    stamp: str
    plan_id: str
    recomputed: bool = False

    def assigned(self):
        return tuple(entry for entry in self.entries if entry.item is not None)

    def verify(self):
        forms = [entry.form for entry in self.entries]
        if len(set(forms)) != len(forms):
            raise ValueError('建议单出现重复登记单')
        if forms != sorted(forms):
            raise ValueError('建议单未按登记单编号定序')
        items = [entry.item for entry in self.assigned()]
        if len(set(items)) != len(items):
            raise ValueError('同一件物品被建议给多张登记单')
        for entry in self.entries:
            if entry.status == STATUS_DEFER:
                if entry.item is not None:
                    raise ValueError('暂缓条目不应占用物品')
                if entry.reason is None:
                    raise ValueError('暂缓条目缺少原因')
                continue
            if entry.status not in (STATUS_PRIMARY, STATUS_FILL):
                raise ValueError('未知建议状态 ' + str(entry.status))
            if entry.item is None or entry.desk is None or entry.shelf is None:
                raise ValueError('先办或补位条目缺少取件地点')
            if entry.reassigned != (entry.source == SOURCE_ALTERNATIVE):
                raise ValueError('改派标记与取值来源不一致')
            if entry.status == STATUS_FILL and not entry.reassigned:
                raise ValueError('补位条目必须来自截位外候选')
        counted = {key: 0 for key in ('primary', 'fill', 'deferred')}
        for entry in self.entries:
            counted[{STATUS_PRIMARY: 'primary', STATUS_FILL: 'fill', STATUS_DEFER: 'deferred'}[entry.status]] += 1
        if self.counts['forms'] != len(self.entries) or self.counts['assigned_items'] != len(items):
            raise ValueError('建议单计数与条目不一致')
        if any(self.counts[key] != value for key, value in counted.items()):
            raise ValueError('建议单状态计数不一致')
        if self.counts['contested_items'] != len(self.contests):
            raise ValueError('建议单争件计数不一致')

    def as_receipt(self):
        return {'plan_id': self.plan_id, 'as_of': self.as_of, 'snapshot_stamp': self.stamp,
                'recomputed': self.recomputed, 'counts': dict(self.counts),
                'entries': [entry.as_receipt() for entry in self.entries],
                'contests': [contest.as_receipt() for contest in self.contests],
                'invalidated': [dict(row) for row in self.invalidated]}
