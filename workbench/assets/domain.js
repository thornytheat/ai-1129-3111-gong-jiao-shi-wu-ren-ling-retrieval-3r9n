function visualization(rows) {
  if (!rows.length) return '<p class="empty">当前登记没有可标记的拾获站点。</p>';
  return `<div class="stopline">${rows.map(row=>`<button type="button" data-id="${text(row.id)}"><strong>${text(row.evidence.found_stop)}</strong><span>${text(row.evidence.custody_desk)}</span><small>晚 ${text(row.evidence.delay_minutes)} 分钟</small></button>`).join('')}</div>`;
}
function evidenceFor(row) {
  const e=row.evidence;
  return evidenceCard(row,[['线路',e.line],['拾获站序',e.found_stop],['落后下车站数',e.stop_gap],['保管地点',e.custody_desk],['货架',e.public_shelf],['吻合特征',e.matching_marks]]);
}
function planRows(entries) {
  return `<div class="plan-list">${entries.map(entry => {
    const where = entry.item ? `${text(entry.item)} · ${text(entry.shelf)} · ${text(entry.desk)}` : text(entry.reason);
    const tag = entry.reassigned ? '补位' : entry.status;
    return `<div class="plan-row"><strong>${text(entry.form)}</strong><span>${text(entry.label)}</span><em>${text(tag)}</em><small>${where}</small></div>`;
  }).join('')}</div>`;
}
function planSummary(plan) {
  const c = plan.counts;
  const contests = plan.contests.map(item => `<li>${text(item.item)} → ${text(item.winner)}（落选 ${text(item.losers.join('、'))}）</li>`).join('');
  const invalid = plan.invalidated.map(item => `<li>${text(item.form)} · ${text(item.item)} 已离柜</li>`).join('');
  return `<div class="kpis plan-kpis"><div><span>张数</span><strong>${c.forms}</strong></div><div><span>先办</span><strong>${c.primary}</strong></div><div><span>补位</span><strong>${c.fill}</strong></div><div><span>暂缓</span><strong>${c.deferred}</strong></div></div>
    ${planRows(plan.entries)}
    ${contests?`<h3>争件裁决</h3><ul class="causes">${contests}</ul>`:''}
    ${invalid?`<h3>离柜失效</h3><ul class="causes">${invalid}</ul>`:''}`;
}
