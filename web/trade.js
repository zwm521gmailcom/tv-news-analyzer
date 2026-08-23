// ── trade.js ───────────────────────────────────────────────
// TV News AI 自主交易页面 (v1.2)
// 5 tabs: dashboard / decisions / positions / history / reflection
(function () {
  const $ = (id) => document.getElementById(id);
  const t = (k) => (window.I18N ? window.I18N.t(k) : k);

  let activeTab = 'dashboard';
  let statusCache = null;

  // ── 工具 ──
  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  }

  function timeAgo(unixSec) {
    if (!unixSec) return '—';
    const s = Math.max(0, Math.floor(Date.now() / 1000 - unixSec));
    if (s < 60) return `${s}s`;
    const m = Math.floor(s / 60);
    if (m < 60) return `${m}m`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h}h`;
    const d = Math.floor(h / 24);
    return `${d}d`;
  }

  function fmtDate(unixSec) {
    if (!unixSec) return '—';
    const d = new Date(unixSec * 1000);
    const yyyy = d.getFullYear();
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const dd = String(d.getDate()).padStart(2, '0');
    const hh = String(d.getHours()).padStart(2, '0');
    const mi = String(d.getMinutes()).padStart(2, '0');
    return `${yyyy}-${mm}-${dd} ${hh}:${mi}`;
  }

  function fmtMoney(n) {
    if (n == null) return '$0';
    const sign = n < 0 ? '-' : '';
    return `${sign}$${Math.abs(n).toFixed(2)}`;
  }

  function showToast(msg, ms = 2500) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.add('show');
    setTimeout(() => el.classList.remove('show'), ms);
  }

  // ── Tab 切换 ──
  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => {
      const tab = btn.dataset.tab;
      document.querySelectorAll('.tab').forEach(b => b.classList.remove('active'));
      document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
      btn.classList.add('active');
      $(`panel-${tab}`).classList.add('active');
      activeTab = tab;
      loadTabData(tab);
    });
  });

  function loadTabData(tab) {
    switch (tab) {
      case 'dashboard':  loadDashboard(); break;
      case 'decisions':  loadDecisions(); break;
      case 'positions':  loadPositions(); break;
      case 'history':    loadHistory();   break;
      case 'reflection': loadReflection(); break;
    }
  }

  // ── Dashboard ──
  async function loadDashboard() {
    try {
      const r = await fetch('/api/trade/status');
      const j = await r.json();
      if (!j.ok) { showToast(j.error || '加载失败'); return; }
      statusCache = j;

      // AI status
      const paused = j.risk.ai_paused;
      const aiVal = $('aiStatusValue');
      const aiSub = $('aiStatusSub');
      if (paused) {
        aiVal.textContent = t('trade.status.paused');
        aiVal.className = 'card-value red';
        aiSub.textContent = '已拒绝所有 AI 角色运行';
      } else {
        aiVal.textContent = t('trade.status.running');
        aiVal.className = 'card-value green';
        aiSub.textContent = '5 角色闭环运行中';
      }

      // Open count (v1.2.1: max_positions = null 表示无限制)
      const maxPos = j.limits.max_positions;
      if (maxPos == null) {
        $('openCount').textContent = `${j.risk.current_open_positions} / ∞`;
        $('openSub').textContent = '无持仓上限';
      } else {
        $('openCount').textContent = `${j.risk.current_open_positions} / ${maxPos}`;
        $('openSub').textContent = `同时持仓上限 ${maxPos}`;
      }

      // Today P&L
      const pnl = j.risk.today_realized_pnl || 0;
      const pnlEl = $('todayPnl');
      pnlEl.textContent = fmtMoney(pnl);
      pnlEl.className = 'card-value ' + (pnl > 0 ? 'green' : (pnl < 0 ? 'red' : 'muted'));
      $('todayPnlSub').textContent = pnl < 0 ? `熔断线 ${fmtMoney(j.limits.max_daily_loss)}` : '未触发熔断';

      // Limits
      $('maxPos').textContent = fmtMoney(j.limits.max_position_usd);
      $('maxPosSub').textContent = '单笔最大 USD';
      $('maxTicker').textContent = fmtMoney(j.limits.max_ticker_usd);
      $('maxPositions').textContent = maxPos == null ? '∞' : maxPos;
      $('maxPositionsSub').textContent = maxPos == null ? t('trade.field.unlimited') : '';
      $('maxDailyLoss').textContent = fmtMoney(j.limits.max_daily_loss);

      // Last timestamps
      if (j.last_advisor && j.last_advisor.ts) {
        $('lastAdvisor').textContent = `${j.last_advisor.date} (${timeAgo(j.last_advisor.ts)}前)`;
      } else {
        $('lastAdvisor').textContent = t('trade.status.empty');
      }
      if (j.last_review && j.last_review.ts) {
        $('lastReview').textContent = `Review: ${j.last_review.date} (${timeAgo(j.last_review.ts)}前)`;
      } else {
        $('lastReview').textContent = 'Review: ' + t('trade.status.empty');
      }
    } catch (e) {
      showToast('加载失败: ' + e.message);
    }
  }

  // ── Decisions ──
  async function loadDecisions() {
    const list = $('decisionsList');
    const loading = $('decisionsLoading');
    loading.textContent = '加载中…';
    loading.style.display = 'block';
    list.innerHTML = '';
    try {
      const r = await fetch('/api/trade/decisions?limit=80');
      const j = await r.json();
      loading.style.display = 'none';
      if (!j.ok || !j.decisions || j.decisions.length === 0) {
        list.innerHTML = renderEmpty('🧠', t('trade.empty.no_decisions'));
        return;
      }
      list.innerHTML = j.decisions.map(renderDecisionRow).join('');
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderDecisionRow(d) {
    const conf = (d.confidence * 100).toFixed(0);
    const dirBadge = d.direction === 'long'
      ? `<span class="badge long" data-i18n="trade.field.long">LONG</span>`
      : `<span class="badge short" data-i18n="trade.field.short">SHORT</span>`;
    const typeBadge = `<span class="badge ${d.decision_type}">${d.decision_type === 'recommendation' ? '推荐' : '持仓建议'}</span>`;
    const statusBadge = `<span class="badge ${d.status}">${escapeHtml(d.status)}</span>`;
    const actionLabel = d.action === 'open' ? '开仓' : (d.action === 'close' ? '平仓' : (d.action === 'hold' ? '持有' : d.action));
    let execErr = '';
    if (d.execution_error) {
      execErr = `<div class="row-reasoning" style="border-left:2px solid var(--red);color:var(--red);">⚠️ ${escapeHtml(d.execution_error)}</div>`;
    }
    return `
      <div class="row">
        <div class="row-header">
          ${typeBadge}
          <span class="row-title">${escapeHtml(d.ticker)}</span>
          ${dirBadge}
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${actionLabel}</span>
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">conf ${conf}%</span>
          ${statusBadge}
          ${d.horizon ? `<span class="badge" style="background:var(--bg-primary);color:var(--text-muted);">${d.horizon}</span>` : ''}
        </div>
        <div class="row-meta">
          <span>📅 <strong>${escapeHtml(d.decision_date)}</strong></span>
          <span>🕒 <strong>${fmtDate(d.created_at)}</strong> (${timeAgo(d.created_at)}前)</span>
          ${d.executed_position_id ? `<span>📌 position #${d.executed_position_id}</span>` : ''}
        </div>
        <div class="row-reasoning">${escapeHtml(d.reasoning || '—')}</div>
        ${d.supporting_themes && d.supporting_themes.length ? `<div class="row-meta"><span>主题: ${d.supporting_themes.map(escapeHtml).join(' · ')}</span></div>` : ''}
        ${d.risks && d.risks.length ? `<div class="row-meta"><span style="color:var(--red);">风险: ${d.risks.map(escapeHtml).join(' · ')}</span></div>` : ''}
        ${execErr}
      </div>
    `;
  }

  // ── Positions ──
  async function loadPositions() {
    const list = $('positionsList');
    const loading = $('positionsLoading');
    loading.style.display = 'block';
    loading.textContent = '加载中…';
    list.innerHTML = '';
    try {
      const r = await fetch('/api/trade/positions?limit=100');
      const j = await r.json();
      loading.style.display = 'none';
      if (!j.ok || !j.positions || j.positions.length === 0) {
        list.innerHTML = renderEmpty('💼', t('trade.empty.no_positions'));
        return;
      }
      list.innerHTML = j.positions.map(renderPositionRow).join('');
      // 绑定手动平仓按钮
      list.querySelectorAll('[data-close-position]').forEach(btn => {
        btn.addEventListener('click', () => onManualClose(parseInt(btn.dataset.closePosition, 10)));
      });
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderPositionRow(p) {
    const dirBadge = p.direction === 'long'
      ? `<span class="badge long">LONG</span>`
      : `<span class="badge short">SHORT</span>`;
    const statusBadge = p.current_status === 'open'
      ? `<span class="badge open">持仓中</span>`
      : `<span class="badge closed">已平仓</span>`;
    let pnlBlock = '';
    if (p.current_status === 'closed') {
      const pnl = p.realized_pnl || 0;
      const pnlPct = p.realized_pnl_pct || 0;
      const cls = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');
      pnlBlock = `<span class="${cls}">P&L: ${fmtMoney(pnl)} (${pnlPct > 0 ? '+' : ''}${pnlPct.toFixed(1)}%)</span>`;
    }
    const closeBtn = p.current_status === 'open'
      ? `<button class="btn danger" data-close-position="${p.id}" style="margin-top:6px;">手动平仓</button>`
      : '';
    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">${escapeHtml(p.ticker)}</span>
          ${dirBadge}
          ${statusBadge}
          <span class="badge" style="background:var(--bg-primary);color:var(--text-muted);">$${(p.quantity_usd || 0).toFixed(0)}</span>
        </div>
        <div class="row-meta">
          <span>📥 入场: <strong>$${(p.entry_price || 0).toFixed(2)}</strong> @ <strong>${escapeHtml(p.entry_date)}</strong></span>
          ${p.exit_price ? `<span>📤 离场: <strong>$${(p.exit_price || 0).toFixed(2)}</strong> @ <strong>${escapeHtml(p.exit_date || '—')}</strong></span>` : ''}
          ${pnlBlock}
          ${p.exit_reason ? `<span style="color:var(--text-muted);">${escapeHtml(p.exit_reason)}</span>` : ''}
        </div>
        ${closeBtn}
      </div>
    `;
  }

  async function onManualClose(positionId) {
    if (!confirm(t('trade.action.confirm_close'))) return;
    try {
      const r = await fetch('/api/trade/positions/close', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({position_id: positionId, reason: 'manual_user_close'}),
      });
      const j = await r.json();
      if (j.ok) {
        showToast(t('trade.msg.close_ok') + `: ${fmtMoney(j.realized_pnl)}`);
        loadPositions();
      } else {
        showToast('✗ ' + (j.error || 'failed'));
      }
    } catch (e) {
      showToast('✗ ' + e.message);
    }
  }

  // ── History (closed positions with AI summary) ──
  async function loadHistory() {
    const list = $('historyList');
    const loading = $('historyLoading');
    loading.style.display = 'block';
    list.innerHTML = '';
    try {
      const r = await fetch('/api/trade/history?limit=50');
      const j = await r.json();
      loading.style.display = 'none';
      if (!j.ok || !j.history || j.history.length === 0) {
        list.innerHTML = renderEmpty('📜', t('trade.empty.no_history'));
        return;
      }
      list.innerHTML = j.history.map(renderHistoryRow).join('');
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderHistoryRow(h) {
    const dirBadge = h.direction === 'long'
      ? `<span class="badge long">LONG</span>`
      : `<span class="badge short">SHORT</span>`;
    const pnl = h.realized_pnl || 0;
    const pnlPct = h.realized_pnl_pct || 0;
    const pnlCls = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');
    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">${escapeHtml(h.ticker)}</span>
          ${dirBadge}
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${h.held_days}d 持仓</span>
          <span class="${pnlCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">${fmtMoney(pnl)} (${pnlPct > 0 ? '+' : ''}${pnlPct.toFixed(1)}%)</span>
        </div>
        <div class="row-meta">
          <span>📥 $${(h.entry_price || 0).toFixed(2)} (${escapeHtml(h.entry_date)})</span>
          <span>→</span>
          <span>📤 $${(h.exit_price || 0).toFixed(2)} (${escapeHtml(h.exit_date)})</span>
          <span>qty <strong>$${(h.quantity_usd || 0).toFixed(0)}</strong></span>
        </div>
        ${h.summary ? `<div class="row-reasoning"><strong>总结：</strong>${escapeHtml(h.summary)}</div>` : ''}
        ${h.what_worked && h.what_worked.length ? `<div class="row-reasoning" style="border-left:2px solid var(--green);"><strong>✓ 哪些做对了：</strong>${h.what_worked.map(escapeHtml).join(' · ')}</div>` : ''}
        ${h.what_didnt && h.what_didnt.length ? `<div class="row-reasoning" style="border-left:2px solid var(--red);"><strong>✗ 哪些没做好：</strong>${h.what_didnt.map(escapeHtml).join(' · ')}</div>` : ''}
        ${h.tags && h.tags.length ? `<div class="row-meta"><span>标签: ${h.tags.map(escapeHtml).join(' · ')}</span>${h.logic_accuracy ? `<span style="color:var(--purple);">逻辑准确度 ${(h.logic_accuracy*100).toFixed(0)}%</span>` : ''}</div>` : ''}
      </div>
    `;
  }

  // ── Reflection ──
  async function loadReflection() {
    const list = $('reflectionList');
    const loading = $('reflectionLoading');
    loading.style.display = 'block';
    list.innerHTML = '';
    try {
      const r = await fetch('/api/trade/reflections?limit=20');
      const j = await r.json();
      loading.style.display = 'none';
      if (!j.ok || !j.reflections || j.reflections.length === 0) {
        list.innerHTML = renderEmpty('🪞', t('trade.empty.no_reflection'));
        return;
      }
      list.innerHTML = j.reflections.map(renderReflectionRow).join('');
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderReflectionRow(s) {
    const wr = (s.win_rate * 100).toFixed(0);
    const avg = s.avg_pnl || 0;
    const avgCls = avg > 0 ? 'pnl-up' : (avg < 0 ? 'pnl-down' : '');
    const adj = s.adjustments || [];
    const adjHtml = adj.length
      ? `<div class="adjustment-list">${adj.map(a => `
          <div class="adjustment-item">
            <span class="adjustment-type">${escapeHtml(a.type || '')}</span>
            <span class="adjustment-tag">${escapeHtml(a.tag || '—')}</span>
            <span class="adjustment-weight">w=${(a.weight || 0).toFixed(2)}</span>
            <span class="adjustment-desc">${escapeHtml(a.description || '')}</span>
          </div>`).join('')}</div>`
      : '<div class="row-reasoning">（无调整）</div>';
    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">📅 ${escapeHtml(s.adjustment_date)}</span>
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${s.total_trades} 笔</span>
          <span class="badge" style="background:var(--green-subtle);color:var(--green);">胜率 ${wr}%</span>
          <span class="${avgCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">均 P&L: ${fmtMoney(avg)}</span>
        </div>
        <div class="row-meta">
          <span>最佳标签: <strong>${escapeHtml(s.best_tag || '—')}</strong></span>
          <span>最差标签: <strong style="color:var(--red);">${escapeHtml(s.worst_tag || '—')}</strong></span>
        </div>
        <div class="section-title">调整建议</div>
        ${adjHtml}
        ${s.reasoning ? `<div class="row-reasoning" style="margin-top:10px;"><strong>反思：</strong>${escapeHtml(s.reasoning)}</div>` : ''}
      </div>
    `;
  }

  // ── 工具函数 ──
  function renderEmpty(icon, text) {
    return `<div class="empty-state"><div class="empty-icon">${icon}</div><div class="empty-text">${escapeHtml(text)}</div></div>`;
  }

  // ── Actions ──
  $('btnPause').addEventListener('click', async () => {
    if (!confirm(t('trade.action.confirm_pause'))) return;
    try {
      const r = await fetch('/api/trade/pause', {method: 'POST'});
      const j = await r.json();
      if (j.ok) {
        showToast(t('trade.msg.pause_ok'));
        loadDashboard();
      } else {
        showToast('✗ ' + (j.error || 'failed'));
      }
    } catch (e) { showToast('✗ ' + e.message); }
  });

  $('btnResume').addEventListener('click', async () => {
    try {
      const r = await fetch('/api/trade/resume', {method: 'POST'});
      const j = await r.json();
      if (j.ok) {
        showToast(t('trade.msg.resume_ok'));
        loadDashboard();
      } else {
        showToast('✗ ' + (j.error || 'failed'));
      }
    } catch (e) { showToast('✗ ' + e.message); }
  });

  $('btnRunDaily').addEventListener('click', () => triggerRun('/api/trade/run/daily', '今日 cycle'));
  $('btnRunReview').addEventListener('click', () => triggerRun('/api/trade/run/review', 'review cycle'));
  $('btnRunReflect').addEventListener('click', () => triggerRun('/api/trade/run/reflect', '自我反思'));

  async function triggerRun(url, label) {
    if (!confirm(t('trade.action.confirm_run'))) return;
    showToast(t('trade.msg.run_loading'), 10000);
    try {
      const r = await fetch(url, {method: 'POST'});
      const j = await r.json();
      if (j.ok !== false) {
        showToast(t('trade.msg.run_ok') + `: ${label}`);
        // 重新加载所有 tab 数据
        if (activeTab === 'dashboard') loadDashboard();
        if (activeTab === 'decisions') loadDecisions();
        if (activeTab === 'positions') loadPositions();
      } else {
        showToast(t('trade.msg.run_fail') + ': ' + (j.error || ''));
      }
    } catch (e) { showToast('✗ ' + e.message); }
  }

  // ── 时钟 ──
  function updateClock() {
    const d = new Date();
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    const ss = String(d.getSeconds()).padStart(2, '0');
    $('clock').textContent = `${hh}:${mm}:${ss}`;
  }
  setInterval(updateClock, 1000);
  updateClock();

  // 初始加载
  loadDashboard();

  // 30s 自动刷新 dashboard（PAUSED 状态变化时立即可见）
  setInterval(() => {
    if (activeTab === 'dashboard') loadDashboard();
  }, 30000);
})();
