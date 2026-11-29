"""同批取件建议的编排规则。

纯函数，只处理已经按登记单整理好的取件意愿（``PickupOption``），不触达台账与检索。

编排目标，按优先级从高到低：

1. 尽量多办单（每单最多一件、每件最多一单的最大匹配）；
2. 同等办单量下尽量多用截位内候选（``先办``），少动截位外候选（``补位``）；
3. 每张单尽量拿到自己顺位更靠前的候选；两单在同一顺位争同一件时，得分更高的单胜出。

共用的公开线索会挡下不安全的改派：截位外候选若与本单更高顺位的候选共用特征，
说明改派后认领人可能把同款认错，宁可 ``暂缓`` 也不自动补位。
"""

from collections import defaultdict

from .contracts import SOURCE_ALTERNATIVE


def shared_clue_sets(blocked, form):
    """把暂缓原因里的线索集合按固定顺序输出。"""
    return tuple(sorted(blocked.get(form, ())))


def higher_options(prefs, form, option):
    return [other for other in prefs[form] if other.rank < option.rank]


def shared_with_higher(prefs, form, option):
    """目标物品与同单更高顺位候选共用的公开线索。"""
    clues = set()
    for higher in higher_options(prefs, form, option):
        clues |= higher.matching_marks & option.matching_marks
    return frozenset(clues)


def feasible_edges(prefs, blocked):
    """为每张登记单给出可参与的取件意愿，并记下因共用线索被挡下的补位线索。"""
    edges = {}
    for form in sorted(prefs):
        allowed = []
        seen_items = set()
        for option in prefs[form]:
            if option.item in seen_items:
                continue
            if option.source == SOURCE_ALTERNATIVE:
                clues = shared_with_higher(prefs, form, option)
                if clues:
                    blocked.setdefault(form, set()).update(clues)
                    continue
            seen_items.add(option.item)
            allowed.append(option)
        edges[form] = allowed
    return edges


def item_penalties(edges):
    """同一物品被多张单想要时，按得分高低编号，作为争件时的温和优先级。"""
    offers = defaultdict(list)
    for form, options in edges.items():
        for option in options:
            offers[option.item].append((form, option.score))
    penalties = {}
    for item, rows in offers.items():
        rows.sort(key=lambda row: (-row[1], row[0]))
        for position, (form, _) in enumerate(rows):
            penalties[(form, item)] = position
    return penalties


def cost_weights(edges):
    """按本批规模定出费用层级，保证「先用截位内」压过任何顺位差异。"""
    max_rank = max((option.rank for options in edges.values() for option in options), default=1)
    widest_contest = max((sum(1 for options in edges.values()
                              for option in options if option.item == item)
                          for item in {option.item for options in edges.values() for option in options}),
                         default=1)
    rank_step = widest_contest + 1
    rank_ceiling = rank_step * (max_rank - 1) + widest_contest
    fill_cost = (len(edges) + 1) * (rank_ceiling + 1)
    return rank_step, fill_cost


def edge_cost(option, penalty, rank_step, fill_cost):
    source = fill_cost if option.source == SOURCE_ALTERNATIVE else 0
    return source + rank_step * (option.rank - 1) + penalty


def assign(edges):
    """用最大流 + 最小费用求一物一单的取件编排。

    返回 ``{form: PickupOption}``，保证：旁落不会因贪心顺序而少办单，
    同等办单量下先办多于补位、顺位更靠前、争件时高分单胜出。
    """
    penalties = item_penalties(edges)
    rank_step, fill_cost = cost_weights(edges)
    forms = sorted(edges)
    items = sorted({option.item for options in edges.values() for option in options})
    form_index = {form: index for index, form in enumerate(forms)}
    item_index = {item: index for index, item in enumerate(items)}
    source = len(forms) + len(items)
    sink = source + 1
    size = sink + 1

    graph = [[] for _ in range(size)]
    # 边：容量、费用、反向边指针、两端、原始意愿
    def connect(u, v, cost, option=None):
        graph[u].append([v, 1, cost, len(graph[v]), option])
        graph[v].append([u, 0, -cost, len(graph[u]) - 1, None])

    for form in forms:
        connect(source, form_index[form], 0)
    for item in items:
        connect(len(forms) + item_index[item], sink, 0)
    for form in forms:
        for option in edges[form]:
            connect(form_index[form], len(forms) + item_index[option.item],
                    edge_cost(option, penalties[(form, option.item)], rank_step, fill_cost), option)

    flow = 0
    inf = float('inf')
    while True:
        dist = [inf] * size
        prev_node = [-1] * size
        prev_edge = [-1] * size
        in_queue = [False] * size
        dist[source] = 0
        queue = [source]
        in_queue[source] = True
        while queue:
            node = queue.pop(0)
            in_queue[node] = False
            for edge_id, edge in enumerate(graph[node]):
                head, capacity, weight, _, _ = edge
                if capacity > 0 and dist[node] + weight < dist[head]:
                    dist[head] = dist[node] + weight
                    prev_node[head] = node
                    prev_edge[head] = edge_id
                    if not in_queue[head]:
                        in_queue[head] = True
                        queue.append(head)
        if dist[sink] == inf:
            break
        node = sink
        while node != source:
            parent = prev_node[node]
            edge = graph[parent][prev_edge[node]]
            edge[1] -= 1
            graph[node][edge[3]][1] += 1
            node = parent
        flow += 1

    choice = {}
    for form in forms:
        for edge in graph[form_index[form]]:
            head, capacity, weight, _, option = edge
            if option is not None and capacity == 0:
                choice[form] = option
    return choice


def adjudicate(prefs):
    """完成一物一单的取件编排。

    返回 ``(assigned, taken, blocked, edges)``：

    * ``assigned``：登记单 → 取到的 ``PickupOption``；
    * ``taken``：已被建议的物品牌照集合；
    * ``blocked``：登记单 → 因共用线索而暂缓补位的线索集合；
    * ``edges``：登记单 → 实际可参与的取件意愿（已剔除被线索挡下的补位）。
    """
    blocked = {}
    edges = feasible_edges(prefs, blocked)
    choice = assign(edges)
    taken = {option.item for option in choice.values()}
    return choice, taken, blocked, edges
