/* Analytics information evaluation dashboard. */
const MARKET_ORDER = ['stock', 'crypto', 'forex', 'futures', 'index', 'economic', 'unknown'];
const MARKET_LABELS = { stock: '股票', crypto: '加密', forex: '外汇', futures: '期货', index: '指数', economic: '宏观', unknown: '未分类' };
const MARKET_COLORS = { stock: '#8964ff', crypto: '#f6a34a', forex: '#58b9ff', futures: '#f0c75e', index: '#26d7a0', economic: '#c084fc', unknown: '#68738b' };
const CHART_TEXT = '#a8b2c9';
const CHART_GRID = 'rgba(135,156,204,.10)';

let charts = {};
let hours = 24;
let latestData = null;

const $ = id => document.getElementById(id);
const number = value => Number(value || 0).toLocaleString('zh-CN');
const percent = (value, digits = 1) => `${(Number(value || 0) * 100).toFixed(digits)}%`;
const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
const marketLabel = market => MARKET_LABELS[market] || market || '未分类';

function formatTime(ts) {
  if (!ts) return '暂无';
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(ts * 1000));
}

function formatWindow(start, end) {
  if (!start || !end) return '暂无窗口';
  return `${formatTime(start)} — ${formatTime(end)}`;
}

function setStatus(kind, text) {
  const el = $('analysisStatus');
  el.className = `status-state ${kind || ''}`;
  el.textContent = text;
}

function setLoading(loading) {
  $('refreshAnalytics').disabled = loading;
  $('hoursSelect').disabled = loading;
  if (loading) setStatus('loading', '更新中...');
}

function destroyCharts() {
  Object.values(charts).forEach(chart => chart && chart.destroy());
  charts = {};
}

function chartOptions(extra = {}) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: { legend: { labels: { color: CHART_TEXT, boxWidth: 10, padding: 12, font: { size: 11 } } } },
    scales: {
      x: { grid: { display: false }, ticks: { color: CHART_TEXT, maxRotation: 0, font: { size: 10 } } },
      y: { beginAtZero: true, grid: { color: CHART_GRID }, ticks: { color: CHART_TEXT, font: { size: 10 } } },
    },
    ...extra,
  };
}

function getCurrentMarket(data) {
  return [...(data.market_dist || [])].sort((a, b) => b.n - a.n)[0] || { market: 'unknown', n: 0 };
}

function getClassifiedMarket(data) {
  return [...(data.market_dist || [])]
    .filter(row => row.market !== 'unknown')
    .sort((a, b) => b.n - a.n)[0] || null;
}

function renderStatus(data) {
  const win = data.window || {};
  $('windowLabel').textContent = `近 ${win.hours || hours} 小时`;
  $('windowRange').textContent = formatWindow(win.start, win.end);
  $('dataAsOf').textContent = formatTime(data.data_as_of);
  $('coverageText').textContent = `${number(data.coverage_hours)} / ${number(win.hours || hours)} 小时`;
  $('scopeLabel').textContent = `当前窗口 · ${win.timezone || 'Asia/Shanghai'}`;
}

function renderAssessment(data) {
  const total = data.total || 0;
  const dominant = getCurrentMarket(data);
  const highRate = data.high_urgency_rate || 0;
  const coverageRatio = (data.coverage_hours || 0) / (data.window?.hours || hours || 1);
  const previousText = data.previous_total == null ? '暂无上一等长窗口对照。' : `上一等长窗口 ${number(data.previous_total)} 条，本窗口${data.total >= data.previous_total ? '增加' : '减少'} ${number(Math.abs(data.total - data.previous_total))} 条。`;
  const quality = coverageRatio >= .75 ? '时间覆盖完整' : coverageRatio >= .4 ? '时间覆盖一般' : '时间覆盖偏低';
  const intensity = highRate >= .15 ? '高紧急度信号偏多' : highRate >= .05 ? '高紧急度信号适中' : '高紧急度信号较少';
  const classified = getClassifiedMarket(data);
  const marketSentence = dominant.market === 'unknown'
    ? `未分类信息占比最高${classified ? `，已分类信息中${marketLabel(classified.market)}领先` : ''}`
    : `${marketLabel(dominant.market)}是当前占比最高的分类`;
  $('assessmentText').textContent = `${quality}，${marketSentence}，${intensity}。`;
  $('assessmentDetail').textContent = `${previousText} 这是一条基于计数和覆盖度的结构判断，不代表资产价格方向。`;
  $('assessmentTags').innerHTML = [
    `最高分类 ${marketLabel(dominant.market)} · ${percent(total ? dominant.n / total : 0)}`,
    ...(classified && dominant.market === 'unknown' ? [`已分类领先 ${marketLabel(classified.market)}`] : []),
    `覆盖 ${percent(coverageRatio)}`,
    `高紧急度 ${percent(highRate)}`,
  ].map(tag => `<span class="assessment-tag">${escapeHtml(tag)}</span>`).join('');
}

function renderDelta(current, previous, label = '较上一窗口') {
  if (previous == null || !previous) return '暂无对照数据';
  const delta = current - previous;
  const sign = delta > 0 ? '+' : '';
  const cls = delta > 0 ? 'delta-up' : delta < 0 ? 'delta-down' : '';
  return `<span class="${cls}">${label} ${sign}${number(delta)}</span>`;
}

function renderKpis(data) {
  const total = data.total || 0;
  const dominant = getCurrentMarket(data);
  const high = (data.urgency_dist || []).find(row => Number(row.urgency) === 3)?.n || 0;
  $('k-total').textContent = number(total);
  $('k-total-sub').innerHTML = `${number(data.flash_count)} 条快讯 · ${renderDelta(total, data.previous_total)}`;
  $('k-coverage').textContent = `${number(data.coverage_hours)}h`;
  $('k-coverage-sub').textContent = `窗口 ${number(data.window?.hours || hours)}h`;
  $('k-avg').textContent = Number(data.avg_per_hour || 0).toFixed(1);
  $('k-avg-sub').textContent = '条 / 有效覆盖小时';
  $('k-high').textContent = number(high);
  $('k-high-sub').textContent = `${percent(data.high_urgency_rate)} 占当前窗口`;
  $('k-dominant').textContent = marketLabel(dominant.market);
  $('k-dominant-sub').textContent = dominant.market === 'unknown'
    ? `${number(dominant.n)} 条 · ${percent(total ? dominant.n / total : 0)} · 建议补齐分类`
    : `${number(dominant.n)} 条 · ${percent(total ? dominant.n / total : 0)}`;
  $('k-concentration').textContent = percent(data.top_source_share);
  $('k-concentration-sub').textContent = `首要来源 ${data.top_sources?.[0]?.provider ? escapeHtml(data.top_sources[0].provider) : '暂无'}`;
}

function renderTimeline(data) {
  const rows = data.hour_series || [];
  const days = new Set(rows.map(row => row.hour.slice(0, 10)));
  const labels = rows.map(row => days.size > 1 ? row.hour.slice(5) : row.hour.slice(11));
  const values = rows.map(row => row.n);
  const peak = values.length ? Math.max(...values) : 0;
  const peakHour = labels[values.indexOf(peak)] || '暂无';
  $('timelineInsight').textContent = values.length ? `峰值出现在 ${peakHour}，共 ${number(peak)} 条；当前窗口合计 ${number(data.total)} 条。` : '当前窗口没有可绘制的新闻时段。';
  charts.timeline = new Chart($('chartTimeline'), {
    type: 'bar', data: { labels, datasets: [{ label: '新闻数', data: values, borderRadius: 4, backgroundColor: values.map(value => value === peak ? '#8964ff' : 'rgba(137,100,255,.42)') }] },
    options: chartOptions({ plugins: { legend: { display: false }, tooltip: { callbacks: { label: ctx => `${number(ctx.parsed.y)} 条` } } } }),
  });
}

function renderMarketHour(data) {
  const rows = data.market_hour_series || [];
  const labels = [...new Set(rows.map(row => row.hour))];
  const datasets = MARKET_ORDER.map(market => ({
    label: marketLabel(market),
    data: labels.map(hour => rows.find(row => row.hour === hour && row.market === market)?.n || 0),
    backgroundColor: `${MARKET_COLORS[market]}b8`, borderColor: MARKET_COLORS[market], borderWidth: 1, stack: 'market',
  })).filter(dataset => dataset.data.some(value => value > 0));
  charts.marketHour = new Chart($('chartMarketHour'), { type: 'bar', data: { labels, datasets }, options: chartOptions({ scales: { x: { stacked: true, grid: { display: false }, ticks: { color: CHART_TEXT, maxRotation: 0, font: { size: 9 } } }, y: { stacked: true, beginAtZero: true, grid: { color: CHART_GRID }, ticks: { color: CHART_TEXT, font: { size: 10 } } } } }) });
}

function renderMarket(data) {
  const rows = data.market_dist || [];
  charts.market = new Chart($('chartMarket'), { type: 'doughnut', data: { labels: rows.map(row => marketLabel(row.market)), datasets: [{ data: rows.map(row => row.n), backgroundColor: rows.map(row => MARKET_COLORS[row.market] || MARKET_COLORS.unknown), borderColor: '#121827', borderWidth: 3 }] }, options: { responsive: true, maintainAspectRatio: false, cutout: '64%', plugins: { legend: { position: 'bottom', labels: { color: CHART_TEXT, boxWidth: 9, padding: 9, font: { size: 10 } } }, tooltip: { callbacks: { label: ctx => `${ctx.label}: ${number(ctx.parsed)} 条 (${percent(ctx.parsed / (data.total || 1))})` } } } } });
}

function renderUrgency(data) {
  const values = { 1: 0, 2: 0, 3: 0 };
  (data.urgency_dist || []).forEach(row => { values[row.urgency] = row.n; });
  $('u1-val').textContent = number(values[1]); $('u2-val').textContent = number(values[2]); $('u3-val').textContent = number(values[3]);
  charts.urgency = new Chart($('chartUrgency'), { type: 'bar', data: { labels: ['低', '中', '高'], datasets: [{ data: [values[1], values[2], values[3]], backgroundColor: ['#68738b', '#f0c75e', '#ff6e78'], borderRadius: 4 }] }, options: chartOptions({ indexAxis: 'y', plugins: { legend: { display: false } } }) });
}

function renderLangMarket(data) {
  const markets = MARKET_ORDER.slice(0, 6);
  const values = data.market_lang || {};
  charts.langMarket = new Chart($('chartLangMarket'), { type: 'bar', data: { labels: markets.map(marketLabel), datasets: [{ label: '英文 EN', data: markets.map(market => values[market]?.en || 0), backgroundColor: '#8964ff', borderRadius: 4 }, { label: '中文 ZH', data: markets.map(market => values[market]?.['zh-Hans'] || 0), backgroundColor: '#26d7a0', borderRadius: 4 }] }, options: chartOptions({ plugins: { legend: { position: 'top' } } }) });
}

function renderRanking(targetId, rows, color) {
  const target = $(targetId);
  if (!rows?.length) { target.innerHTML = '<div class="state">暂无数据</div>'; return; }
  const max = rows[0].n || 1;
  const total = latestData?.total || 1;
  target.innerHTML = rows.slice(0, 12).map((row, index) => `<div class="rank-row"><span class="rank-num">${index + 1}</span><span class="rank-name" title="${escapeHtml(row.provider || row.symbol)}">${escapeHtml(row.provider || row.symbol)}</span><div class="rank-bar-wrap"><div class="rank-bar" style="width:${(row.n / max * 100).toFixed(1)}%;background:${color}"></div></div><span class="rank-val">${number(row.n)}</span><span class="rank-share">${percent(row.n / total)}</span></div>`).join('');
}

function renderPeriodChart(canvasId, periods) {
  if (!periods?.length) return;
  charts[canvasId] = new Chart($(canvasId), { type: 'bar', data: { labels: periods.map(row => row.period), datasets: [{ label: '英文', data: periods.map(row => row.en), backgroundColor: '#8964ff', stack: 'lang', borderRadius: 3 }, { label: '中文', data: periods.map(row => row.zh), backgroundColor: '#26d7a0', stack: 'lang', borderRadius: 3 }] }, options: chartOptions({ plugins: { legend: { position: 'top', labels: { boxWidth: 9, font: { size: 10 } } }, tooltip: { callbacks: { afterBody: items => `合计: ${number(periods[items[0].dataIndex].total)} 条` } } }, scales: { x: { stacked: true, grid: { display: false }, ticks: { color: CHART_TEXT, maxTicksLimit: 8, maxRotation: 0, font: { size: 9 } } }, y: { stacked: true, beginAtZero: true, grid: { color: CHART_GRID }, ticks: { color: CHART_TEXT, font: { size: 9 } } } } }) });
}

async function fetchJson(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const data = await response.json();
  if (data.ok === false) throw new Error(data.error || '接口返回失败');
  return data;
}

async function loadPeriodStats() {
  const [daily, weekly, monthly] = await Promise.all([
    fetchJson('/api/analytics/period?type=day&limit=30'),
    fetchJson('/api/analytics/period?type=week&limit=26'),
    fetchJson('/api/analytics/period?type=month&limit=24'),
  ]);
  renderPeriodChart('chartDaily', daily.periods);
  renderPeriodChart('chartWeekly', weekly.periods);
  renderPeriodChart('chartMonthly', monthly.periods);
}

function renderDashboard(data) {
  latestData = data;
  if (!data.total) {
    destroyCharts();
    $('dashboardContent').hidden = true;
    $('analyticsEmpty').hidden = false;
    setStatus('', '当前窗口无数据');
    return;
  }
  $('analyticsEmpty').hidden = true;
  $('dashboardContent').hidden = false;
  destroyCharts();
  renderStatus(data); renderAssessment(data); renderKpis(data); renderTimeline(data); renderMarketHour(data); renderMarket(data); renderUrgency(data); renderLangMarket(data);
  renderRanking('sourceRanking', data.top_sources, '#8964ff');
  renderRanking('symbolRanking', data.top_symbols, '#f6a34a');
}

async function loadAll() {
  setLoading(true);
  $('analyticsError').hidden = true;
  try {
    const data = await fetchJson(`/api/analytics?hours=${hours}`);
    renderDashboard(data);
    if (data.total) await loadPeriodStats();
    setStatus('', data.total ? `已更新 · ${formatTime(Math.floor(Date.now() / 1000))}` : '当前窗口无数据');
  } catch (error) {
    $('dashboardContent').hidden = true;
    $('analyticsEmpty').hidden = true;
    $('analyticsError').textContent = `分析数据加载失败：${error.message}。请稍后刷新。`;
    $('analyticsError').hidden = false;
    setStatus('error', '加载失败');
  } finally { setLoading(false); }
}

document.addEventListener('DOMContentLoaded', () => {
  $('hoursSelect').addEventListener('change', event => { hours = Number(event.target.value); loadAll(); });
  $('refreshAnalytics').addEventListener('click', loadAll);
  loadAll();
  setInterval(loadAll, 60000);
});
