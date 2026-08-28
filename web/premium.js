// ── premium.js ───────────────────────────────────────────────
// 资产溢价标签页 v1.2.3+ Phase 3
// 4 个 API 端点 + 200/300/365/400/500 天窗口 + 模态框详情页
(function () {
  const $ = (id) => document.getElementById(id);
  const t = (k) => (window.I18N ? window.I18N.t(k) : k);

  let summaryCache = null;
  let lastFetchTs = 0;

  // v1.2.3+: Category Heatmap（重点是看类别，不是具体标的）
  let activeCategory = null;  // null = 没选任何类别
  let activeSummaryFilter = null;  // null = summary cards 未选；all/overvalued/undervalued
  let activeCountry = 'all';  // 只从最新监控快照生成的国家/地区筛选

  // ── 工具 ──
  function fmtMoney(n) {
    if (n == null || isNaN(n)) return '—';
    const abs = Math.abs(n);
    let str;
    if (abs >= 1000) str = abs.toLocaleString('en-US', { maximumFractionDigits: 2 });
    else if (abs >= 1) str = abs.toFixed(2);
    else str = abs.toFixed(4);
    return (n < 0 ? '-$' : '$') + str;
  }
  function fmtPct(v) {
    if (v == null || isNaN(v)) return '—';
    const sign = v > 0 ? '+' : (v < 0 ? '' : '');
    return sign + v.toFixed(2) + '%';
  }
  function fmtDate(unix) {
    if (!unix) return '—';
    const d = new Date(unix * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }
  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  // 16 个类别的中文标签（用于 heatmap 和筛选显示）
  const CATEGORY_LABELS = {
    all_assets:      '全部资产',
    core_assets:     '核心资产',
    stock_index:    '股票指数',
    stock_etf:      '宽基 ETF',
    sector_etf:     '行业股票 ETF',
    country_etf:    '国家/区域 ETF',
    bond:           '主权债券与利率',
    credit_bond:    '公司债与信用',
    reit:           'REIT / 房地产',
    commodity:      '农产品商品',
    commodity_etf:  '综合商品',
    precious_metals:'贵金属',
    energy:         '能源',
    industrial_metals: '工业金属',
    fx:             '货币对',
    crypto:         '加密现货',
    crypto_etf:     '加密 ETF / ETP',
    volatility:     '波动率与另类',
  };
  function catLabel(c) { return CATEGORY_LABELS[c] || c; }
  function catEmoji(c) {
    return ({ all_assets: '📋', core_assets: '⭐', stock_index: '📈', stock_etf: '🌐', sector_etf: '🏭', country_etf: '🌏', bond: '🏛️',
              credit_bond: '💳', reit: '🏘️', commodity: '🌾', commodity_etf: '🧺', precious_metals: '🥇',
              energy: '🛢', industrial_metals: '⚙️', fx: '💱', volatility: '⚡', crypto: '₿', crypto_etf: '🏦' })[c] || '📊';
  }

  function countryQuery() {
    return activeCountry && activeCountry !== 'all'
      ? `&country=${encodeURIComponent(activeCountry)}`
      : '';
  }

  // ── 时光机 + Events ──

  async function loadAvailableSnapshots() {
    try {
      const r = await fetch('/api/premium/available_snapshots?limit=30');
      const j = await r.json();
      if (!j.ok) return;
      const sel = $('snapshotSelect');
      // 清空除第一项外的所有 option
      while (sel.options.length > 1) sel.remove(1);
      j.snapshots.forEach(s => {
        const opt = document.createElement('option');
        opt.value = s.snapshot_at;
        opt.textContent = `${s.snapshot_at_iso} (${s.ticker_count} ${t('premium.label.total')})`;
        sel.appendChild(opt);
      });
    } catch (e) {
      console.warn('loadAvailableSnapshots failed:', e);
    }
  }

  async function timeTravelTo(ts) {
    if (!ts) {
      // 取消选择 = 回最新
      await loadSummary();
      return;
    }
    try {
      const r = await fetch(`/api/premium/snapshot_at?ts=${ts}${countryQuery()}`);
      const j = await r.json();
      if (!j.ok || j.count === 0) {
        showEmpty();
        return;
      }
      // 把 snapshot_at 注入到 summary 显示
      $('snapshotStamp').textContent = `${t('premium.timemachine.time_traveling')}: ${j.snapshot_at_iso}`;
      // 复用 summary 渲染逻辑但用 j.items 作为 rows
      renderTimeMachineView(j);
    } catch (e) {
      console.warn('timeTravelTo failed:', e);
    }
  }

  function renderTimeMachineView(j) {
    // 临时复用 summary 渲染
    const rows = j.items;
    const latest_ts = j.snapshot_at;
    const overvalued = [], undervalued = [], neutral = [];
    let total_premium = 0, cnt = 0;
    const by_cat = {};
    rows.forEach(r => {
      const cat = r.category;
      by_cat.setdefault ? null : null;  // placeholder
      by_cat[cat] = by_cat[cat] || { overvalued: 0, undervalued: 0, neutral: 0, total_premium: 0, count: 0 };
      by_cat[cat].count++;
      const p200 = r.effective_premium_pct != null ? r.effective_premium_pct : r.premium_pct_ma500;
      if (p200 == null) {
        neutral.push(r); by_cat[cat].neutral++;
      } else if (p200 > 0) {
        overvalued.push(r); by_cat[cat].overvalued++; total_premium += p200; cnt++;
        by_cat[cat].total_premium += p200;
      } else {
        undervalued.push(r); by_cat[cat].undervalued++; total_premium += p200; cnt++;
        by_cat[cat].total_premium += p200;
      }
    });
    $('totalCount').textContent = rows.length;
    $('overvaluedCount').textContent = overvalued.length;
    $('undervaluedCount').textContent = undervalued.length;
    $('overvaluedPct').textContent = `${rows.length ? (overvalued.length / rows.length * 100).toFixed(0) : 0}% ${t('premium.of_total')}`;
    $('undervaluedPct').textContent = `${rows.length ? (undervalued.length / rows.length * 100).toFixed(0) : 0}% ${t('premium.of_total')}`;
    const avg = cnt ? total_premium / cnt : 0;
    const avgEl = $('avgPremium');
    avgEl.textContent = fmtPct(avg);
    avgEl.className = 'card-value ' + (avg > 0 ? 'up' : (avg < 0 ? 'down' : ''));

    activeCategory = null;
    activeSummaryFilter = 'all';
    setSummaryCardActive('all');
    $('allAssetsCount').textContent = rows.length;
    $('assetUniverseStatus').textContent = `${rows.length} ${t('premium.label.total')}`;
    $('allAssetsSection').style.display = 'block';
    $('allAssetsTitle').textContent = '时光机';
    renderAllAssets(rows);
    bindDetailRows('listBody-all');
  }

  $('btnTimeTravel').addEventListener('click', () => {
    const sel = $('snapshotSelect');
    timeTravelTo(sel.value);
  });

  // v1.2.3+: Category Heatmap（取代 tabs）
  // 默认无选中类别，heatmap 显示所有
  // 点 heatmap 卡片 → 加载该类别的 ticker 列表
  // 再点同一卡片 → 取消选择（回到 heatmap）

  // ── Summary ──
  async function loadCountryOptions() {
    try {
      const r = await fetch('/api/premium/countries');
      const j = await r.json();
      if (!j.ok) return;
      const select = $('countryFilter');
      const current = activeCountry;
      select.innerHTML = '<option value="all">全部国家/地区</option>' +
        (j.items || []).map(item => `<option value="${escapeHtml(item.country)}">${escapeHtml(item.country)} · ${item.count}</option>`).join('');
      if ([...select.options].some(option => option.value === current)) {
        select.value = current;
      } else {
        activeCountry = 'all';
        select.value = 'all';
      }
      $('countryFilterCount').textContent = `${t('premium.sub.monitored')} ${j.total_monitored || 0} · ${t('premium.sub.available')} ${j.total_available ?? 0} · ${j.items?.length || 0} ${t('premium.sub.country_groups')}`;
    } catch (e) {
      console.warn('loadCountryOptions failed:', e);
    }
  }

  function onCountryChange(country) {
    activeCountry = country || 'all';
    activeCategory = null;
    activeSummaryFilter = null;
    setSummaryCardActive(null);
    $('allAssetsSection').style.display = 'none';
    loadSummary();
  }

  async function loadSummary() {
    // v1.2.3+: 保存滚动位置，避免 innerHTML 替换重置到顶部
    const _scrollY = window.scrollY;
    try {
      try {
        const r = await fetch(`/api/premium/summary?country=${encodeURIComponent(activeCountry)}`);
        const j = await r.json();
        if (!j.ok) { showEmpty(); return; }
        if (j.empty) {
          showEmpty();
          return;
        }
        summaryCache = j;
        lastFetchTs = Date.now();

        // 时间戳
        $('snapshotStamp').textContent = `${t('premium.stamp')}: ${j.snapshot_at_iso || fmtDate(j.snapshot_at)}`;

        const t2 = j.totals;
        $('totalCount').textContent = t2.all;
        $('totalSub').textContent = `${t('premium.sub.monitored')} ${t2.registered ?? t2.all} · ${t('premium.click_detail')}`;
        $('overvaluedCount').textContent = t2.overvalued;
        $('undervaluedCount').textContent = t2.undervalued;
        $('overvaluedPct').textContent = `${t2.all ? (t2.overvalued / t2.all * 100).toFixed(0) : 0}% ${t('premium.of_total')}`;
        $('undervaluedPct').textContent = `${t2.all ? (t2.undervalued / t2.all * 100).toFixed(0) : 0}% ${t('premium.of_total')}`;

        const avg = t2.avg_premium_pct;
        const avgEl = $('avgPremium');
        avgEl.textContent = fmtPct(avg);
        avgEl.className = 'card-value ' + (avg > 0 ? 'up' : (avg < 0 ? 'down' : ''));

        // v1.2.3+: 加载 category heatmap
        loadHeatmap();
        // 明细表默认收起；刷新时保留用户当前选中的类别。
        if (activeCategory) {
          loadCategoryTickerList(activeCategory);
        } else if (activeSummaryFilter) {
          loadSummaryDetails(activeSummaryFilter);
        } else {
          $('allAssetsSection').style.display = 'none';
        }
      } catch (e) {
        console.error('loadSummary failed:', e);
        showEmpty();
      }
    } finally {
      // 恢复滚动位置（避免自动刷新跳到顶部）
      if (_scrollY > 0) {
        // 用 requestAnimationFrame 等 DOM 渲染完再恢复
        requestAnimationFrame(() => window.scrollTo(0, _scrollY));
      }
    }
  }

  function setSummaryCardActive(filter) {
    document.querySelectorAll('[data-summary-filter]').forEach(el => {
      el.classList.toggle('active', el.dataset.summaryFilter === filter);
    });
  }

  function getEffectivePremium(item) {
    return item.effective_premium_pct != null
      ? Number(item.effective_premium_pct)
      : (item.premium_pct_ma500 != null ? Number(item.premium_pct_ma500) : null);
  }

  function summaryFilterLabel(filter) {
    return ({ all: '监控总数', overvalued: '高估资产', undervalued: '低估资产' })[filter] || '监控总数';
  }

  async function loadSummaryDetails(filter) {
    $('allAssetsSection').style.display = 'block';
    $('allAssetsTitle').textContent = `📋 ${summaryFilterLabel(filter)}`;
    $('listBody-all').innerHTML = '<div class="loading">Loading…</div>';
    setSummaryCardActive(filter);
    try {
      const r = await fetch(`/api/premium/by_category?category=all&limit=all${countryQuery()}`);
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || 'load summary details failed');
      const items = (j.items || []).filter(item => {
        const premium = getEffectivePremium(item);
        if (filter === 'overvalued') return premium != null && premium > 0;
        if (filter === 'undervalued') return premium != null && premium < 0;
        return true;
      });
      $('allAssetsCount').textContent = items.length;
      $('assetUniverseStatus').textContent = `${items.length} ${t('premium.label.total')}`;
      renderAllAssets(items);
      bindDetailRows('listBody-all');
    } catch (e) {
      $('listBody-all').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div></div>`;
    }
  }

  function onSummaryCardClick(filter) {
    activeSummaryFilter = filter;
    activeCategory = null;
    loadHeatmap();
    loadSummaryDetails(filter);
  }

  function bindSummaryCards() {
    document.querySelectorAll('[data-summary-filter]').forEach(el => {
      const activate = () => onSummaryCardClick(el.dataset.summaryFilter);
      el.addEventListener('click', activate);
      el.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          activate();
        }
      });
    });
  }

  // ── v1.2.3+: Category Heatmap ──

  async function loadHeatmap() {
    try {
      const r = await fetch(`/api/premium/by_category_heatmap?country=${encodeURIComponent(activeCountry)}`);
      const j = await r.json();
      if (!j.ok || !j.items) {
        $('categoryHeatmap').innerHTML = `<div class="loading">${t('premium.empty.no_snapshot')}</div>`;
        return;
      }
      $('categoryHeatmap').innerHTML = j.items.map(renderCategoryCard).join('');
      // 绑定 click
      $('categoryHeatmap').querySelectorAll('[data-cat]').forEach(el => {
        el.addEventListener('click', () => onCategoryClick(el.dataset.cat));
      });
    } catch (e) {
      $('categoryHeatmap').innerHTML = `<div class="loading">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div>`;
    }
  }

  function renderCategoryCard(cat) {
    const medianValue = cat.median_premium_pct || 0;
    const dir = medianValue > 1 ? 'up' : (medianValue < -1 ? 'down' : 'flat');
    const selected = (cat.category === activeCategory) ? ' selected' : '';
    // bar width: scale premium to 0-100% (cap at ±30%)
    const cap = 30;
    const clamped = Math.max(-cap, Math.min(cap, medianValue));
    const widthPct = Math.abs(clamped) / cap * 50;  // 0-50% of bar
    return `
      <div class="category-card ${dir}${selected}" data-cat="${escapeHtml(cat.category)}">
        <div class="cat-name">${catEmoji(cat.category)} ${escapeHtml(catLabel(cat.category))}</div>
        <div class="cat-count">${cat.total} 标的 · ${cat.overvalued}高估/${cat.undervalued}低估</div>
        <div class="cat-premium">${fmtPct(medianValue)}</div>
        <div class="cat-meta">${cat.valid_count || 0} 有效 · ${cat.complete_500d_pct || 0}% 500D完整</div>
        <div class="cat-bar"><div class="cat-bar-fill" style="width:${widthPct}%;"></div></div>
      </div>
    `;
  }

  async function loadAllAssets() {
    $('listBody-all').innerHTML = '<div class="loading">Loading…</div>';
    try {
      const r = await fetch(`/api/premium/by_category?category=all&limit=all${countryQuery()}`);
      const j = await r.json();
      if (!j.ok) throw new Error(j.error || 'load all assets failed');
      $('allAssetsCount').textContent = j.count;
      $('assetUniverseStatus').textContent = `${j.count} ${t('premium.label.total')}`;
      renderAllAssets(j.items);
      bindDetailRows('listBody-all');
    } catch (e) {
      $('listBody-all').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div></div>`;
    }
  }

  function renderAllAssets(items) {
    $('listBody-all').innerHTML = items.length
      ? items.map((item, idx) => renderListRow(item, idx + 1)).join('')
      : `<div class="empty"><div class="empty-text">${t('premium.empty.no_data')}</div></div>`;
  }

  function bindDetailRows(containerId) {
    $(containerId).querySelectorAll('[data-detail-ticker]').forEach(el => {
      el.addEventListener('click', () => openDetailModal(el.dataset.detailTicker, el.dataset.detailName));
    });
  }

  function onCategoryClick(cat) {
    if (activeCategory === cat) {
      // 再点同一类别 → 取消选择（回到纯 heatmap）
      activeCategory = null;
      $('allAssetsSection').style.display = 'none';
      loadHeatmap();
      return;
    }
    activeCategory = cat;
    activeSummaryFilter = null;
    setSummaryCardActive(null);
    loadHeatmap();  // 重渲染（高亮 selected）
    loadCategoryTickerList(cat);
  }

  async function loadCategoryTickerList(category) {
    $('allAssetsSection').style.display = 'block';
    $('allAssetsTitle').textContent = `${catEmoji(category)} ${catLabel(category)}`;
    $('listBody-all').innerHTML = '<div class="loading">Loading…</div>';
    try {
      const apiCategory = category === 'all_assets' ? 'all' : category;
      const r = await fetch(`/api/premium/by_category?category=${encodeURIComponent(apiCategory)}&limit=all${countryQuery()}`);
      const j = await r.json();
      if (!j.ok || !j.items || j.items.length === 0) {
        $('listBody-all').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.no_data')}</div></div>`;
        $('allAssetsCount').textContent = '0';
        return;
      }
      $('allAssetsCount').textContent = j.count;
      $('assetUniverseStatus').textContent = `${j.count} ${t('premium.label.total')}`;
      renderAllAssets(j.items);
      bindDetailRows('listBody-all');
    } catch (e) {
      $('listBody-all').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div></div>`;
    }
  }

  function showEmpty() {
    $('totalCount').textContent = '—';
    $('overvaluedCount').textContent = '—';
    $('undervaluedCount').textContent = '—';
    $('avgPremium').textContent = '—';
    activeCategory = null;
    activeSummaryFilter = null;
    setSummaryCardActive(null);
    $('allAssetsSection').style.display = 'none';
    document.querySelectorAll('[id^="listBody-"]').forEach(el => {
      el.innerHTML = `<div class="empty"><div class="empty-icon">—</div><div class="empty-text">${t('premium.empty.no_snapshot')}</div></div>`;
    });
  }

  // ── Category table (v1.2.3+: 由 onCategoryClick 触发，逻辑移到 loadCategoryTickerList) ──
  function renderCatSummary(cat, stats, totalRows) {
    if (!stats) {
      return `<div class="cat-summary-stat"><span class="label">${catLabel(cat)}</span> ${totalRows} ${t('premium.label.total')}</div>`;
    }
    return `
      <div class="cat-summary-stat">
        <span><span class="label">${t('premium.label.total')}:</span><strong>${stats.count}</strong></span>
        <span><span class="label">${t('premium.label.overvalued')}:</span><span class="v up">${stats.overvalued}</span></span>
        <span><span class="label">${t('premium.label.undervalued')}:</span><span class="v down">${stats.undervalued}</span></span>
        <span><span class="label">${t('premium.label.neutral')}:</span><span class="v flat">${stats.neutral}</span></span>
        <span><span class="label">${t('premium.label.avg')}:</span><span class="v ${stats.avg_premium_pct > 0 ? 'up' : (stats.avg_premium_pct < 0 ? 'down' : 'flat')}">${fmtPct(stats.avg_premium_pct)}</span></span>
      </div>
    `;
  }

  function renderListRow(item, rank) {
    // v1.2.3+: 用最长可用窗口估值（优先 500 天，后端负责逐级兜底）
    // 优先 effective_premium_pct（COALESCE 兜底），fallback ma_500
    const p500 = item.effective_premium_pct != null ? item.effective_premium_pct : item.premium_pct_ma500;
    const cls = p500 == null ? '' : (p500 > 0 ? 'up' : (p500 < 0 ? 'down' : 'flat'));
    const quality = item.data_quality || (item.ma_500 != null ? 'complete' : (p500 != null ? 'partial' : 'unavailable'));
    const qualityLabel = quality === 'complete' ? '500D' : (quality === 'partial' ? '部分' : '缺失');
    return `
      <div class="list-row" data-detail-ticker="${escapeHtml(item.ticker)}" data-detail-name="${escapeHtml(item.name_zh || '—')}" title="${t('premium.click_detail')}">
        <div class="rank">${rank}</div>
        <div class="name-zh">${escapeHtml(item.name_zh || '—')}<span class="data-quality ${quality}">${qualityLabel}</span></div>
        <div class="ticker">${escapeHtml(item.ticker)}</div>
        <div class="num">${fmtMoney(item.current_price)}</div>
        <div class="num ${item.ma_200 == null ? 'muted' : ''}">${item.ma_200 == null ? '—' : fmtMoney(item.ma_200)}</div>
        <div class="num ${item.ma_365 == null ? 'muted' : ''}">${item.ma_365 == null ? '—' : fmtMoney(item.ma_365)}</div>
        <div class="num ${item.ma_500 == null ? 'muted' : ''}">${item.ma_500 == null ? '—' : fmtMoney(item.ma_500)}</div>
        <div class="pct ${cls}">${fmtPct(p500)}</div>
      </div>
    `;
  }

  // ── Detail modal ──
  function openDetailModal(ticker, nameZh) {
    const modal = $('detailModal');
    $('modalTicker').textContent = `${nameZh || '—'} · ${ticker}`;
    $('modalBody').innerHTML = `<div class="loading">Loading…</div>`;
    modal.classList.add('active');
    loadDetail(ticker);
  }
  function closeDetailModal() {
    $('detailModal').classList.remove('active');
  }

  async function loadDetail(ticker) {
    try {
      const r = await fetch(`/api/premium/ticker/${encodeURIComponent(ticker)}?days=90`);
      const j = await r.json();
      if (!j.ok || j.count === 0) {
        $('modalBody').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.no_history')}</div></div>`;
        return;
      }
      const hist = j.history;
      const latest = hist[hist.length - 1];
      const earliest = hist[0];

      const spark = renderSparkline(hist);

      $('modalBody').innerHTML = `
        <div class="modal-section">
          <h4>${t('premium.modal.stats')}</h4>
          <div class="modal-stat-row"><span class="label">${t('premium.col.price')}</span><span>${fmtMoney(latest.current_price)}</span></div>
          <div class="modal-stat-row"><span class="label">200天</span><span>${latest.ma_200 == null ? '—' : fmtMoney(latest.ma_200)}</span></div>
          <div class="modal-stat-row"><span class="label">300天</span><span>${latest.ma_300 == null ? '—' : fmtMoney(latest.ma_300)}</span></div>
          <div class="modal-stat-row"><span class="label">365天</span><span>${latest.ma_365 == null ? '—' : fmtMoney(latest.ma_365)}</span></div>
          <div class="modal-stat-row"><span class="label">500天</span><span>${latest.ma_500 == null ? '—' : fmtMoney(latest.ma_500)}</span></div>
          <div class="modal-stat-row"><span class="label">vs 200天</span><span class="v ${latest.premium_pct_ma200 > 0 ? 'up' : (latest.premium_pct_ma200 < 0 ? 'down' : 'flat')}">${fmtPct(latest.premium_pct_ma200)}</span></div>
          <div class="modal-stat-row"><span class="label">vs 300天</span><span class="v ${latest.premium_pct_ma300 > 0 ? 'up' : (latest.premium_pct_ma300 < 0 ? 'down' : 'flat')}">${fmtPct(latest.premium_pct_ma300)}</span></div>
          <div class="modal-stat-row"><span class="label">vs 365天</span><span class="v ${latest.premium_pct_ma365 > 0 ? 'up' : (latest.premium_pct_ma365 < 0 ? 'down' : 'flat')}">${fmtPct(latest.premium_pct_ma365)}</span></div>
          <div class="modal-stat-row"><span class="label">vs 500天</span><span class="v ${latest.premium_pct_ma500 > 0 ? 'up' : (latest.premium_pct_ma500 < 0 ? 'down' : 'flat')}">${fmtPct(latest.premium_pct_ma500)}</span></div>
          <div class="modal-stat-row"><span class="label">${t('premium.modal.data_points')}</span><span>${latest.data_points || '—'}</span></div>
        </div>
        <div class="modal-section">
          <h4>${t('premium.modal.sparkline')} · ${hist.length} ${t('premium.modal.days')}</h4>
          <div class="sparkline">${spark}</div>
          <div style="display:flex;justify-content:space-between;font-family:var(--font-mono);font-size:10px;color:var(--muted);margin-top:6px;">
            <span>${fmtDate(earliest.snapshot_at)}</span>
            <span>${fmtDate(latest.snapshot_at)}</span>
          </div>
        </div>
        <div class="modal-section">
          <h4>${t('premium.timemachine.events')}</h4>
          <div id="modalEvents"><div class="loading">Loading…</div></div>
        </div>
      `;
      // 加载 events
      loadModalEvents(ticker);
    } catch (e) {
      $('modalBody').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div></div>`;
    }
  }

  function renderSparkline(history) {
    if (!history || history.length < 2) return '';
    const values = history.map(h => h.effective_premium_pct != null ? h.effective_premium_pct : h.premium_pct_ma500).filter(v => v != null);
    if (values.length < 2) return `<div class="loading">${t('premium.modal.no_sparkline')}</div>`;
    const w = 600, h = 80, pad = 6;
    const min = Math.min(...values);
    const max = Math.max(...values);
    const range = max - min || 1;
    const points = values.map((v, i) => {
      const x = pad + (i / (values.length - 1)) * (w - 2 * pad);
      const y = pad + (1 - (v - min) / range) * (h - 2 * pad);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
    const zeroY = values.includes(0) ? null : pad + (1 - (0 - min) / range) * (h - 2 * pad);
    const colorLine = values[values.length - 1] > 0 ? 'var(--premium-up)' : 'var(--premium-down)';
    return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" xmlns="http://www.w3.org/2000/svg" preserveAspectRatio="none" style="display:block;width:100%;height:auto;">
      ${zeroY != null ? `<line x1="${pad}" y1="${zeroY.toFixed(1)}" x2="${w - pad}" y2="${zeroY.toFixed(1)}" stroke="var(--border-hi)" stroke-width="1" stroke-dasharray="3,3"/>` : ''}
      <polyline points="${points}" fill="none" stroke="${colorLine}" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>
    </svg>`;
  }

  async function loadModalEvents(ticker) {
    try {
      const r = await fetch(`/api/premium/events/${encodeURIComponent(ticker)}?days=7`);
      const j = await r.json();
      const el = $('modalEvents');
      if (!j.ok || !j.events || j.events.length === 0) {
        el.innerHTML = `<div class="empty"><div class="empty-text">${t('premium.timemachine.no_events')}</div></div>`;
        return;
      }
      el.innerHTML = `<div class="event-list">${j.events.map(renderEventRow).join('')}</div>`;
    } catch (e) {
      $('modalEvents').innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}</div></div>`;
    }
  }

  function renderEventRow(ev) {
    const sent = ev.sentiment || 'neutral';
    const conf = ((ev.confidence || 0) * 100).toFixed(0);
    const tickers = (ev.tickers_affected || []).join(', ');
    return `
      <div class="event-row sentiment-${sent}">
        <div class="head">
          <span class="tag">${escapeHtml(ev.tag)}</span>
          <span class="conf">conf ${conf}% · ${sent}</span>
        </div>
        ${ev.title ? `<div style="color:var(--paper);font-size:11px;margin-top:2px;">${escapeHtml((ev.title || '').slice(0, 100))}</div>` : ''}
        ${ev.reasoning ? `<div class="reasoning">${escapeHtml(ev.reasoning)}</div>` : ''}
        ${tickers ? `<div class="tickers">tickers: ${escapeHtml(tickers)}</div>` : ''}
      </div>
    `;
  }

  // ── 时钟 ──
  function updateClock() {
    const d = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    $('clock').textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  // ── v1.2.3+: 更新日志 modal ──
  const logState = { page: 1, pageSize: 10, total: 0, totalPages: 0 };

  async function openUpdateLog() {
    logState.page = 1;
    $('logModal').classList.add('active');
    await loadUpdateLog();
  }

  function closeUpdateLog() {
    $('logModal').classList.remove('active');
  }

  async function loadUpdateLog() {
    const list = $('logList');
    const bar = $('logSummaryBar');
    list.innerHTML = `<div class="loading">${t('premium.update_log.loading')}</div>`;
    try {
      const r = await fetch(`/api/premium/available_snapshots?page=${logState.page}&page_size=${logState.pageSize}`);
      const j = await r.json();
      if (!j.ok) {
        list.innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(j.error || 'unknown')}</div></div>`;
        return;
      }
      logState.total = j.total;
      logState.totalPages = j.total_pages;
      // 顶部 summary
      bar.innerHTML = `${t('premium.update_log.total')}: <b>${j.total}</b> · ${t('premium.update_log.page')} <b>${j.page}</b> / ${j.total_pages || 1}`;
      // 列表
      if (!j.snapshots || j.snapshots.length === 0) {
        list.innerHTML = `<div class="empty"><div class="empty-text">${t('premium.update_log.empty')}</div></div>`;
      } else {
        list.innerHTML = renderLogHeader() + j.snapshots.map(renderLogRow).join('');
      }
      // 翻页
      $('logPageInfo').textContent = `${j.page} / ${j.total_pages || 1}`;
      $('logPrev').disabled = !j.has_prev;
      $('logNext').disabled = !j.has_next;
    } catch (e) {
      list.innerHTML = `<div class="empty"><div class="empty-text">${t('premium.empty.error')}: ${escapeHtml(e.message)}</div></div>`;
    }
  }

  function renderLogHeader() {
    return `<div class="log-row log-row-head">
      <div>${t('premium.update_log.col_time')}</div>
      <div>${t('premium.update_log.col_meta')}</div>
      <div style="text-align:right;">${t('premium.update_log.col_avg')}</div>
      <div style="text-align:right;">${t('premium.update_log.col_over')}</div>
      <div style="text-align:right;">${t('premium.update_log.col_under')}</div>
    </div>`;
  }

  function renderLogRow(s) {
    const avg = s.avg_premium_pct || 0;
    const dir = avg > 0.5 ? 'up' : (avg < -0.5 ? 'down' : 'flat');
    const sign = avg > 0 ? '+' : '';
    const cat = s.category_count || 0;
    return `<div class="log-row">
      <div class="log-time">${escapeHtml(s.snapshot_at_iso)}</div>
      <div>
        <div>${s.ticker_count} ${t('premium.update_log.tickers')} · ${cat} ${t('premium.update_log.categories')}</div>
        <div class="log-counts" style="text-align:left; color:var(--muted); margin-top:2px;">${t('premium.update_log.written_at')}: ${escapeHtml(s.created_at_iso)}</div>
      </div>
      <div class="log-avg ${dir}" style="text-align:right;">${sign}${avg.toFixed(2)}%</div>
      <div class="log-counts"><span class="over">${s.overvalued_count || 0}</span> ${t('premium.update_log.over')}</div>
      <div class="log-counts"><span class="under">${s.undervalued_count || 0}</span> ${t('premium.update_log.under')}</div>
    </div>`;
  }

  // ── 绑定 ──
  $('modalClose').addEventListener('click', closeDetailModal);
  $('detailModal').addEventListener('click', (e) => {
    if (e.target.id === 'detailModal') closeDetailModal();
  });
  // v1.2.3+: 更新日志 modal 绑定
  $('btnUpdateLog').addEventListener('click', openUpdateLog);
  $('logModalClose').addEventListener('click', closeUpdateLog);
  $('logModal').addEventListener('click', (e) => {
    if (e.target.id === 'logModal') closeUpdateLog();
  });
  $('logPrev').addEventListener('click', () => {
    if (logState.page > 1) { logState.page--; loadUpdateLog(); }
  });
  $('logNext').addEventListener('click', () => {
    if (logState.page < logState.totalPages) { logState.page++; loadUpdateLog(); }
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      if ($('logModal').classList.contains('active')) closeUpdateLog();
      else if ($('detailModal').classList.contains('active')) closeDetailModal();
    }
  });

  setInterval(updateClock, 1000);
  updateClock();
  $('countryFilter').addEventListener('change', (event) => onCountryChange(event.target.value));
  bindSummaryCards();
  loadCountryOptions();
  loadSummary();

  // 每60s 自动 refresh summary（dashboard 模式）
  // v1.2.3+: 标签页不可见时跳过；modal 打开时跳过；避免打扰用户阅读
  setInterval(() => {
    if (document.hidden) return;                                       // 标签页切走
    if ($('detailModal') && $('detailModal').classList.contains('active')) return;  // modal 打开
    if ($('logModal') && $('logModal').classList.contains('active')) return;       // log 打开
    if (Date.now() - lastFetchTs > 30000) loadSummary();
  }, 60000);
})();
