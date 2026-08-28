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

  const scheduleRoleOrder = ['global_narrative', 'review', 'premium_snapshot', 'period_insights', 'trade_daily', 'trade_reflector'];

  function nextRunLabel(role, info, nowMs = Date.now()) {
    const at = Number(info && info.last_run_at);
    const now = new Date(nowMs);
    if (role === 'global_narrative' || role === 'review') {
      if (at > 1000000000) {
        const nextAt = at * 1000 + 6 * 60 * 60 * 1000;
        if (nextAt > nowMs) return `下次约 ${fmtDate(nextAt / 1000).slice(11)}`;
      }
      return '下一轮由调度器检查';
    }
    const dailyTimes = {
      premium_snapshot: [3, 30],
      period_insights: [4, 0],
      trade_daily: [4, 1],
      trade_reflector: [23, 0],
    };
    const target = dailyTimes[role];
    if (!target) return info.schedule || '按计划';
    const next = new Date(now);
    next.setHours(target[0], target[1], 0, 0);
    if (next.getTime() <= nowMs) next.setDate(next.getDate() + 1);
    return `下次 ${String(target[0]).padStart(2, '0')}:${String(target[1]).padStart(2, '0')}`;
  }

  function renderSystemBanner(status, phaseData) {
    const banner = $('systemBanner');
    if (!banner) return;
    const paused = Boolean(status && status.risk && status.risk.ai_paused);
    const roles = phaseData && phaseData.roles ? Object.values(phaseData.roles) : [];
    const failed = roles.filter(info => info.status === 'fail' || Number(info.fail_count) > 0);
    const alertActive = Boolean(phaseData && phaseData.alert && phaseData.alert.active);
    let state = 'ok';
    let title = t('trade.status.running');
    let sub = t('trade.banner.running_sub');
    if (paused) {
      state = 'paused';
      title = t('trade.status.paused');
      sub = t('trade.banner.paused_sub');
    } else if (failed.length) {
      state = 'fail';
      title = t('trade.banner.failure_title');
      sub = `${failed.length} 个调度角色需要处理：${failed.map(info => info.label).join('、')}`;
    } else if (alertActive) {
      state = 'warning';
      title = t('trade.banner.alert_title');
      sub = t('trade.banner.alert_sub');
    }
    banner.dataset.state = state;
    $('systemBannerTitle').textContent = title;
    $('systemBannerSub').textContent = sub;
    $('systemBannerUpdated').textContent = `${t('trade.banner.updated')} ${fmtDate(Date.now() / 1000)}`;
  }

  function renderScheduleList(roles) {
    const list = $('scheduleList');
    if (!list) return;
    list.innerHTML = scheduleRoleOrder.map(role => {
      const info = roles && roles[role] ? roles[role] : {
        label: role,
        emoji: '•',
        schedule: '—',
        status: 'never_run',
        fail_count: 0,
      };
      const at = Number(info.last_run_at);
      const validAt = at > 1000000000;
      const state = info.status === 'fail' || Number(info.fail_count) > 0 ? 'fail' : (validAt && info.status === 'ok' ? 'ok' : 'never');
      const statusLabel = state === 'ok' ? t('trade.phase.status_ok') : (state === 'fail' ? t('trade.phase.status_fail') : t('trade.phase.status_never'));
      const lastRun = validAt ? `${timeAgo(at)}前` : t('trade.phase.status_never');
      const failure = Number(info.fail_count) > 0 ? ` · ${t('trade.phase.fail_count')}×${info.fail_count}` : '';
      const duration = info.duration_ms != null ? ` · ${info.duration_ms < 1000 ? info.duration_ms + 'ms' : (info.duration_ms / 1000).toFixed(1) + 's'}` : '';
      const error = state === 'fail' && info.error_msg ? ` · ${escapeHtml(info.error_msg)}` : '';
      return `<div class="schedule-item ${state}">
        <div class="schedule-icon">${escapeHtml(info.emoji || '•')}</div>
        <div class="schedule-copy"><div class="schedule-name">${escapeHtml(info.label || role)}</div><div class="schedule-meta">${escapeHtml(info.schedule || '按计划')} · ${escapeHtml(nextRunLabel(role, info))}${error}</div></div>
        <div class="schedule-status"><strong>${statusLabel}</strong><small>${lastRun}${failure}${duration}</small></div>
      </div>`;
    }).join('');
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

      renderSystemBanner(j, null);

      // Open count + 持仓聚合 (position_stats)
      const maxPos = j.limits.max_positions;
      const currentOpen = Number.isFinite(Number(j.risk.current_open_positions))
        ? Number(j.risk.current_open_positions)
        : 0;
      if (maxPos == null) {
        $('openCount').textContent = `${currentOpen} / ∞`;
        $('openSub').textContent = '无持仓上限';
      } else {
        $('openCount').textContent = `${currentOpen} / ${maxPos}`;
        $('openSub').textContent = `同时持仓上限 ${maxPos}`;
      }

      const ps = j.position_stats || {};
      $('totalExposure').textContent = fmtMoney(ps.total_exposure_usd || 0);
      const uPnl = ps.unrealized_pnl || 0;
      const uPnlEl = $('unrealizedPnl');
      uPnlEl.textContent = fmtMoney(uPnl);
      uPnlEl.className = 'card-value ' + (uPnl > 0 ? 'green' : (uPnl < 0 ? 'red' : 'muted'));
      const uPct = ps.unrealized_pnl_pct_weighted || 0;
      $('unrealizedPnlSub').textContent = uPct
        ? `${uPct > 0 ? '+' : ''}${uPct.toFixed(2)}% 加权`
        : (ps.open_count ? '等待行情…' : '无持仓');

      // 表现最好 / 最差
      if (ps.top_performer) {
        $('topPerformer').textContent = ps.top_performer.ticker;
        $('topPerformerSub').textContent = fmtMoney(ps.top_performer.pnl);
      } else {
        $('topPerformer').textContent = '—';
        $('topPerformerSub').textContent = '无持仓';
      }
      if (ps.worst_performer) {
        $('worstPerformer').textContent = ps.worst_performer.ticker;
        $('worstPerformerSub').textContent = fmtMoney(ps.worst_performer.pnl);
      } else {
        $('worstPerformer').textContent = '—';
        $('worstPerformerSub').textContent = '无持仓';
      }

      // Today P&L (已实现)
      const pnl = j.risk.today_realized_pnl || 0;
      const pnlEl = $('todayPnl');
      pnlEl.textContent = fmtMoney(pnl);
      pnlEl.className = 'card-value ' + (pnl > 0 ? 'green' : (pnl < 0 ? 'red' : 'muted'));
      $('todayPnlSub').textContent = pnl < 0 ? `熔断线 ${fmtMoney(j.limits.max_daily_loss)}` : '未触发熔断';

      // Limits
      $('maxPos').textContent = fmtMoney(j.limits.max_position_usd);
      $('maxTicker').textContent = fmtMoney(j.limits.max_ticker_usd);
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
      if (j.last_reflect && j.last_reflect.ts) {
        $('lastReflect').textContent = `${j.last_reflect.date} (${timeAgo(j.last_reflect.ts)}前)`;
        $('lastReflectSub').textContent = `总调整: ${ps.open_count || 0} 持仓待 review`;
      } else {
        $('lastReflect').textContent = t('trade.status.empty');
        $('lastReflectSub').textContent = '';
      }

      // 加载 phase_stats（监控每个 AI role 的运行状态）
      try {
        const psR = await fetch('/api/trade/phase_stats');
        const psJ = await psR.json();
        if (psJ.ok) {
          renderScheduleList(psJ.roles);
          renderSystemBanner(j, psJ);
          const alertSummary = $('alertSummary');
          if (psJ.alert && psJ.alert.active) {
            alertSummary.textContent = `${t('trade.phase.alert_active')}：${t('trade.banner.alert_sub')}`;
            alertSummary.classList.add('active');
          } else {
            alertSummary.textContent = '';
            alertSummary.classList.remove('active');
          }
          $('riskSummarySub').textContent = psJ.alert && psJ.alert.active
            ? t('trade.banner.alert_sub')
            : t('trade.risk_safe_sub');
        } else {
          renderScheduleList(null);
          renderSystemBanner(j, null);
          $('riskSummarySub').textContent = `调度状态读取失败：${psJ.error || '未知错误'}`;
        }
      } catch (e) {
        renderScheduleList(null);
        renderSystemBanner(j, null);
        $('riskSummarySub').textContent = `调度状态读取失败：${e.message}`;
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
      // 绑定新闻 ID 点击 → 弹模态框
      list.querySelectorAll('[data-news-id]').forEach(el => {
        el.addEventListener('click', () => openNewsModal(el.dataset.newsId));
      });
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  // ── 新闻详情模态框 ──
  async function openNewsModal(newsId) {
    const modal = $('newsModal');
    const body = $('newsModalBody');
    modal.style.display = 'flex';
    body.textContent = '加载中…';
    try {
      const r = await fetch(`/api/news_detail?id=${encodeURIComponent(newsId)}`);
      const j = await r.json();
      if (j.error) {
        body.textContent = '加载失败: ' + j.error;
        return;
      }
      body.innerHTML = `
        <h4 style="font-size:16px; margin-bottom:12px; color:var(--text-primary);">${escapeHtml(j.title || '—')}</h4>
        <div class="row-meta" style="margin-bottom:12px;">
          <span>🌐 <strong>${escapeHtml(j.lang || '—')}</strong></span>
          <span>📅 ${escapeHtml(j.market || '—')}</span>
          <span>🔥 urgency ${j.urgency || 0}</span>
          ${j.provider ? `<span>📰 ${escapeHtml(j.provider)}</span>` : ''}
        </div>
        ${j.short_desc ? `<div class="row-reasoning" style="margin-bottom:12px;"><strong>摘要：</strong>${escapeHtml(j.short_desc)}</div>` : ''}
        ${j.story_body ? `<div class="row-reasoning" style="margin-bottom:12px;"><strong>正文：</strong>${escapeHtml(j.story_body).substring(0, 2000)}${j.story_body.length > 2000 ? '...' : ''}</div>` : ''}
        ${j.symbols && j.symbols.length ? `<div class="row-meta"><span>🏷️ 关联 ticker: ${j.symbols.map(escapeHtml).join(', ')}</span></div>` : ''}
        ${j.link ? `<div class="row-meta"><a href="${escapeHtml(j.link)}" target="_blank" style="color:var(--purple);">🔗 原始链接</a></div>` : ''}
      `;
    } catch (e) {
      body.textContent = '加载失败: ' + e.message;
    }
  }

  function closeNewsModal() {
    $('newsModal').style.display = 'none';
  }

  // 绑定关闭按钮（页面加载时执行一次）
  $('newsModalClose').addEventListener('click', closeNewsModal);
  $('newsModal').addEventListener('click', (e) => {
    if (e.target.id === 'newsModal') closeNewsModal();  // 点击背景关闭
  });

  function renderDecisionRow(d) {
    const conf = (d.confidence * 100).toFixed(0);
    // 方向（长/短）— 用 i18n，badge 内中文/英文自动切
    const dirLabel = d.direction === 'long' ? t('trade.field.long') : t('trade.field.short');
    const dirBadge = `<span class="badge ${d.direction === 'long' ? 'long' : 'short'}">${dirLabel}</span>`;
    // 类型（推荐/持仓建议）
    const typeLabel = d.decision_type === 'recommendation' ? t('trade.field.tag_open') : t('trade.field.tag_holding');
    const typeBadge = `<span class="badge ${d.decision_type}">${typeLabel}</span>`;
    // 持仓建议是观察结果，不进入执行队列；展示状态需要结合关联仓位。
    const statusLabel = decisionDisplayStatus(d);
    const statusBadge = `<span class="badge ${escapeHtml(decisionDisplayStatusClass(d))}">${escapeHtml(statusLabel)}</span>`;
    const actionLabel = d.action === 'open' ? '开仓' : (d.action === 'close' ? '平仓' : (d.action === 'hold' ? '持有' : (d.action === 'trim' ? '减仓' : d.action)));
    let execErr = '';
    if (d.execution_error) {
      execErr = `<div class="row-reasoning" style="border-left:2px solid var(--red);color:var(--red);">⚠️ ${escapeHtml(d.execution_error)}</div>`;
    }
    // 引用链（v1.2.1 修复后才有真实数据）
    const refDecs = (d.references_decision_ids || []).filter(x => x != null);
    const refSums = (d.references_summary_ids || []).filter(x => x != null);
    let refsHtml = '';
    if (refDecs.length || refSums.length || d.references_strategy_id) {
      const parts = [];
      if (refDecs.length) parts.push(`<span>↗ 引用决策 ${refDecs.length} 条</span>`);
      if (refSums.length) parts.push(`<span>📜 引用历史 summary ${refSums.length} 条</span>`);
      if (d.references_strategy_id) parts.push(`<span style="color:var(--purple);">🧠 引用策略 #${d.references_strategy_id}</span>`);
      refsHtml = `<div class="row-meta" style="opacity:0.85;">${parts.join(' · ')}</div>`;
    }
    // horizon 值（daily/3day/weekly/monthly → 中文/英文）
    const horizonMap = {
      'daily': t('trade.field.horizon_daily'),
      '3day':  t('trade.field.horizon_3day'),
      'weekly': t('trade.field.horizon_weekly'),
      'monthly': t('trade.field.horizon_monthly'),
    };
    const horizonLabel = d.horizon ? (horizonMap[d.horizon] || d.horizon) : '';
    return `
      <div class="row">
        <div class="row-header">
          ${typeBadge}
          <span class="row-title">${escapeHtml(d.ticker)}</span>
          ${d.tv_ticker && d.tv_ticker !== d.ticker ? `<span style="color:var(--text-muted);font-size:11px;">(${escapeHtml(d.tv_ticker)})</span>` : ''}
          ${dirBadge}
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${actionLabel}</span>
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${t('trade.field.conf_label')} ${conf}%</span>
          ${statusBadge}
          ${horizonLabel ? `<span class="badge" style="background:var(--bg-primary);color:var(--text-muted);">${escapeHtml(horizonLabel)}</span>` : ''}
        </div>
        <div class="row-meta">
          <span>📅 <strong>${escapeHtml(d.decision_date)}</strong></span>
          <span>🕒 <strong>${fmtDate(d.created_at)}</strong> (${timeAgo(d.created_at)}前)</span>
          ${d.executed_position_id ? `<span>📌 position #${d.executed_position_id}</span>` : ''}
          ${d.universe_size != null ? `<span>🌐 候选 ${d.universe_size} 个</span>` : ''}
          ${d.candidate_tickers && d.candidate_tickers.length ? `<span style="color:var(--text-muted);">候选: ${d.candidate_tickers.slice(0, 5).map(escapeHtml).join(', ')}${d.candidate_tickers.length > 5 ? ' ...' : ''}</span>` : ''}
        </div>
        <div class="row-reasoning">${escapeHtml(d.reasoning || '—')}</div>
        ${d.supporting_themes && d.supporting_themes.length ? `<div class="row-meta"><span>主题: ${d.supporting_themes.map(escapeHtml).join(' · ')}</span></div>` : ''}
        ${d.supporting_news_ids && d.supporting_news_ids.length ? `<div class="row-meta">
          <span style="color:var(--blue);">📰 引用新闻:</span>
          ${d.supporting_news_ids.map(nid => `<span class="badge" style="background:var(--blue-subtle);color:var(--blue);cursor:pointer;margin-right:4px;" data-news-id="${escapeHtml(nid)}">#${escapeHtml(nid)}</span>`).join('')}
        </div>` : ''}
        ${d.risks && d.risks.length ? `<div class="row-meta"><span style="color:var(--red);">风险: ${d.risks.map(escapeHtml).join(' · ')}</span></div>` : ''}
        ${refsHtml}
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
      const r = await fetch('/api/trade/positions?status=open&limit=100');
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
    const dirLabel = p.direction === 'long' ? t('trade.field.long') : t('trade.field.short');
    const dirBadge = `<span class="badge ${p.direction === 'long' ? 'long' : 'short'}">${dirLabel}</span>`;
    const statusBadge = p.current_status === 'open'
      ? `<span class="badge open">持仓中</span>`
      : `<span class="badge closed">已平仓</span>`;
    let pnlBlock = '';
    if (p.current_status === 'closed') {
      const pnl = p.realized_pnl || 0;
      const pnlPct = p.realized_pnl_pct || 0;
      const cls = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');
      pnlBlock = `<span class="${cls}">已实现 P&L: ${fmtMoney(pnl)} (${pnlPct > 0 ? '+' : ''}${pnlPct.toFixed(1)}%)</span>`;
    } else {
      // open 持仓：显示当前价 + 浮盈亏
      const cur = p.current_price;
      const uPnl = p.unrealized_pnl;
      const uPnlPct = p.unrealized_pnl_pct;
      if (cur != null && cur > 0) {
        const pnlCls = uPnl > 0 ? 'pnl-up' : (uPnl < 0 ? 'pnl-down' : '');
        pnlBlock = `
          <span>📈 当前: <strong>$${cur.toFixed(2)}</strong></span>
          <span class="${pnlCls}">浮盈亏: ${fmtMoney(uPnl)} (${uPnlPct > 0 ? '+' : ''}${uPnlPct.toFixed(1)}%)</span>
        `;
      } else {
        pnlBlock = `<span style="color:var(--text-muted);">📈 当前: — (price_client 无数据)</span>`;
      }
      if (p.days_held != null) {
        pnlBlock += `<span style="color:var(--text-muted);">持有 ${p.days_held}d</span>`;
      }
    }
    const closeBtn = p.current_status === 'open'
      ? `<button class="btn danger" data-close-position="${p.id}" style="margin-top:6px;">手动平仓</button>`
      : '';
    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">${escapeHtml(p.ticker)}</span>
          ${p.tv_ticker && p.tv_ticker !== p.ticker ? `<span style="color:var(--text-muted);font-size:11px;">(${escapeHtml(p.tv_ticker)})</span>` : ''}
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
    const dirLabel = h.direction === 'long' ? t('trade.field.long') : t('trade.field.short');
    const dirBadge = `<span class="badge ${h.direction === 'long' ? 'long' : 'short'}">${dirLabel}</span>`;
    const pnl = h.realized_pnl || 0;
    const pnlPct = h.realized_pnl_pct || 0;
    const pnlCls = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');

    // 总结时间：判断 AI 是否已经 summarizer 过
    const summaryTs = h.summary_generated_at;
    const summaryBadge = summaryTs
      ? `<span style="color:var(--text-muted);font-size:11px;" title="${fmtDate(summaryTs)}">✓ 已总结 (${timeAgo(summaryTs)}前)</span>`
      : `<span style="color:var(--yellow);font-size:11px;">⚠ 待总结</span>`;

    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">${escapeHtml(h.ticker)}</span>
          ${dirBadge}
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${h.held_days}d 持仓</span>
          ${summaryBadge}
          <span class="${pnlCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">${fmtMoney(pnl)} (${pnlPct > 0 ? '+' : ''}${pnlPct.toFixed(1)}%)</span>
        </div>
        <div class="row-meta">
          <span>📥 $${(h.entry_price || 0).toFixed(2)} (${escapeHtml(h.entry_date)})</span>
          <span>→</span>
          <span>📤 $${(h.exit_price || 0).toFixed(2)} (${escapeHtml(h.exit_date)})</span>
          <span>qty <strong>$${(h.quantity_usd || 0).toFixed(0)}</strong></span>
        </div>
        ${h.summary ? `<div class="row-reasoning"><strong>总结：</strong>${escapeHtml(h.summary)}</div>` : ''}
        ${h.key_turning_point ? `<div class="row-reasoning" style="border-left:2px solid var(--yellow);"><strong>⚡ 转折点：</strong>${escapeHtml(h.key_turning_point)}</div>` : ''}
        ${h.what_worked && h.what_worked.length ? `<div class="row-reasoning" style="border-left:2px solid var(--green);"><strong>✓ 哪些做对了：</strong>${h.what_worked.map(escapeHtml).join(' · ')}</div>` : ''}
        ${h.what_didnt && h.what_didnt.length ? `<div class="row-reasoning" style="border-left:2px solid var(--red);"><strong>✗ 哪些没做好：</strong>${h.what_didnt.map(escapeHtml).join(' · ')}</div>` : ''}
        ${(h.related_news_ids && h.related_news_ids.length) ? `<div class="row-meta"><span style="color:var(--blue);">📰 关联新闻: ${h.related_news_ids.map(escapeHtml).join(', ')}</span></div>` : ''}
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
      } else {
        list.innerHTML = j.reflections.map(renderReflectionRow).join('');
      }
    } catch (e) {
      loading.style.display = 'none';
      list.innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }

    // 按 ticker 表现
    try {
      const tR = await fetch('/api/trade/by_ticker');
      const tJ = await tR.json();
      const tEl = $('byTickerTable');
      if (tJ.ok && tJ.items && tJ.items.length > 0) {
        tEl.outerHTML = renderByTickerTable(tJ.items);
      } else {
        tEl.outerHTML = renderEmpty('📊', '暂无成交');
      }
    } catch (e) {
      $('byTickerTable').textContent = '加载失败: ' + e.message;
    }

    // 按 horizon 表现
    try {
      const hR = await fetch('/api/trade/by_horizon');
      const hJ = await hR.json();
      const hEl = $('byHorizonTable');
      if (hJ.ok && hJ.items && hJ.items.length > 0) {
        hEl.outerHTML = renderByHorizonTable(hJ.items);
      } else {
        hEl.outerHTML = renderEmpty('📊', '暂无成交');
      }
    } catch (e) {
      $('byHorizonTable').textContent = '加载失败: ' + e.message;
    }
  }

  function renderReflectionRow(s) {
    const wr = (s.win_rate * 100).toFixed(0);
    const avg = s.avg_pnl || 0;
    const avgPct = s.avg_pnl_pct || 0;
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

    // confidence_in_patterns: {tag: score}
    const patterns = s.confidence_in_patterns || {};
    const patternEntries = Object.entries(patterns).sort((a, b) => b[1] - a[1]);
    const patternHtml = patternEntries.length
      ? `<div class="row-meta" style="display:flex;flex-wrap:wrap;gap:6px;margin-top:4px;">
          ${patternEntries.map(([tag, score]) => {
            const pct = (score * 100).toFixed(0);
            const cls = score >= 0.7 ? 'green' : (score <= 0.3 ? 'red' : '');
            return `<span class="badge ${cls ? `badge-${cls}` : ''}" style="background:var(--bg-primary);color:var(--${cls || 'text-secondary'});font-family:var(--font-mono);">${escapeHtml(tag)} ${pct}%</span>`;
          }).join('')}
        </div>`
      : '';

    // applied_count：反思被使用的次数（v1.2.1 修复后才有真实数据）
    const applied = s.applied_count != null ? s.applied_count : 0;
    const appliedBadge = applied > 0
      ? `<span class="badge" style="background:var(--purple-subtle);color:var(--purple);" title="本次反思被 Advisor 引用的次数">已用 ${applied} 次</span>`
      : '';

    return `
      <div class="row">
        <div class="row-header">
          <span class="row-title">📅 ${escapeHtml(s.adjustment_date)}</span>
          <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${s.total_trades} 笔</span>
          <span class="badge" style="background:var(--green-subtle);color:var(--green);">胜率 ${wr}%</span>
          ${appliedBadge}
          <span class="${avgCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">均 P&L: ${fmtMoney(avg)} (${avgPct > 0 ? '+' : ''}${avgPct.toFixed(1)}%)</span>
        </div>
        <div class="row-meta">
          <span>最佳标签: <strong style="color:var(--green);">${escapeHtml(s.best_tag || '—')}</strong></span>
          <span>最差标签: <strong style="color:var(--red);">${escapeHtml(s.worst_tag || '—')}</strong></span>
        </div>
        <div class="section-title">调整建议</div>
        ${adjHtml}
        ${patternEntries.length ? `<div class="section-title" style="margin-top:10px;">📊 模式 confidence</div>${patternHtml}` : ''}
        ${s.reasoning ? `<div class="row-reasoning" style="margin-top:10px;"><strong>反思：</strong>${escapeHtml(s.reasoning)}</div>` : ''}
      </div>
    `;
  }

  // ── 按 ticker 表现 ──
  function renderByTickerTable(items) {
    let html = '<div class="list">';
    for (const it of items) {
      const pnlCls = it.total_pnl > 0 ? 'pnl-up' : (it.total_pnl < 0 ? 'pnl-down' : '');
      const wr = it.total > 0 ? Math.round(it.wins / it.total * 100) : 0;
      html += `
        <div class="row">
          <div class="row-header">
            <span class="row-title">${escapeHtml(it.ticker)}</span>
            <span class="badge ${it.direction === 'long' ? 'long' : 'short'}">${escapeHtml(it.direction.toUpperCase())}</span>
            <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${it.total} 笔</span>
            <span class="badge" style="background:var(--green-subtle);color:var(--green);">胜率 ${wr}%</span>
            <span class="${pnlCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">${fmtMoney(it.total_pnl)}</span>
          </div>
          <div class="row-meta">
            <span>均 P&L: <strong>${fmtMoney(it.avg_pnl)}</strong></span>
            <span>均 %: <strong>${it.avg_pnl_pct > 0 ? '+' : ''}${Number(it.avg_pnl_pct).toFixed(1)}%</strong></span>
            <span>均持仓: <strong>${Number(it.avg_held_days).toFixed(1)}d</strong></span>
          </div>
        </div>`;
    }
    html += '</div>';
    return html;
  }

  // ── 按 horizon 表现 ──
  function renderByHorizonTable(items) {
    let html = '<div class="list">';
    for (const it of items) {
      const pnlCls = it.total_pnl > 0 ? 'pnl-up' : (it.total_pnl < 0 ? 'pnl-down' : '');
      const wr = it.total > 0 ? Math.round(it.wins / it.total * 100) : 0;
      html += `
        <div class="row">
          <div class="row-header">
            <span class="row-title">${escapeHtml(it.horizon)}</span>
            <span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${it.total} 笔</span>
            <span class="badge" style="background:var(--green-subtle);color:var(--green);">胜率 ${wr}%</span>
            <span class="${pnlCls}" style="font-family:var(--font-mono);font-weight:700;margin-left:auto;">${fmtMoney(it.total_pnl)}</span>
          </div>
          <div class="row-meta">
            <span>均 P&L: <strong>${fmtMoney(it.avg_pnl)}</strong></span>
            <span>均 %: <strong>${it.avg_pnl_pct > 0 ? '+' : ''}${Number(it.avg_pnl_pct).toFixed(1)}%</strong></span>
            <span>均持仓: <strong>${Number(it.avg_held_days).toFixed(1)}d</strong></span>
            <span>盈利: <strong style="color:var(--green);">${it.wins}</strong> 亏损: <strong style="color:var(--red);">${it.losses}</strong></span>
          </div>
        </div>`;
    }
    html += '</div>';
    return html;
  }

  // ── Detail workspace overrides ──
  // The original row renderers remain as compatibility fallbacks; these compact
  // renderers are the active layout for the four detail tabs.
  let decisionsData = [];
  let positionsData = [];
  let historyData = [];
  let reflectionsData = [];
  let decisionsSummaryMeta = null;

  function detailMetric(label, value, tone = '', sub = '') {
    const subline = sub ? `<div class="detail-metric-sub">${escapeHtml(sub)}</div>` : '';
    return `<div class="detail-metric"><div class="detail-metric-label">${escapeHtml(label)}</div><div class="detail-metric-value ${tone}">${escapeHtml(value)}</div>${subline}</div>`;
  }

  function setDetailOptions(selectId, values, labels = {}) {
    const el = $(selectId);
    if (!el) return;
    const current = el.value || 'all';
    const unique = [...new Set(values.filter(v => v != null && String(v) !== '').map(String))];
    el.innerHTML = `<option value="all">${escapeHtml(t('trade.detail.filter_all'))}</option>` + unique.map(value => `<option value="${escapeHtml(value)}">${escapeHtml(labels[value] || value)}</option>`).join('');
    el.value = unique.includes(current) ? current : 'all';
  }

  function bindDetailFilter(selectId, render) {
    const el = $(selectId);
    if (!el || el.dataset.bound === '1') return;
    el.dataset.bound = '1';
    el.addEventListener('change', render);
  }

  function bindNewsLinks(list) {
    list.querySelectorAll('[data-news-id]').forEach(el => {
      el.addEventListener('click', () => openNewsModal(el.dataset.newsId));
    });
  }

  function isExecutionPending(d) {
    const eligible = d.execution_eligible != null
      ? d.execution_eligible
      : (d.decision_type === 'recommendation' && d.action === 'open');
    return Boolean(eligible && d.status === 'pending' && d.execution_current !== false);
  }

  function decisionDisplayStatus(d) {
    if (d.decision_type === 'holding_advice') {
      const linkedStatus = d.linked_position && d.linked_position.status;
      if (linkedStatus === 'open') return t('trade.field.holding_observing');
      if (linkedStatus === 'closed') return t('trade.field.holding_closed');
      return t('trade.field.holding_unlinked');
    }
    if (d.status === 'pending' && d.execution_current === false) {
      return t('trade.field.stale_pending');
    }
    return ({
      pending: t('trade.field.pending'),
      executed: t('trade.field.executed'),
      skipped: t('trade.field.skipped'),
      failed: t('trade.field.failed'),
      cancelled: t('trade.field.cancelled'),
    })[d.status] || d.status || '—';
  }

  function decisionStatusKey(d) {
    if (d.decision_type === 'holding_advice') {
      const linkedStatus = d.linked_position && d.linked_position.status;
      if (linkedStatus === 'open') return 'holding_observing';
      if (linkedStatus === 'closed') return 'holding_closed';
      return 'holding_unlinked';
    }
    if (d.status === 'pending' && d.execution_current === false) return 'stale_pending';
    return d.status || '';
  }

  function decisionDisplayStatusClass(d) {
    if (d.decision_type !== 'holding_advice') {
      return (d.status === 'pending' && d.execution_current === false) ? 'cancelled' : (d.status || '');
    }
    const linkedStatus = d.linked_position && d.linked_position.status;
    return linkedStatus === 'open' ? 'open' : (linkedStatus === 'closed' ? 'closed' : 'cancelled');
  }

  function renderDecisionSummary(items = decisionsData, summaryMeta = decisionsSummaryMeta) {
    const pending = items.filter(isExecutionPending).length;
    const executed = items.filter(d => d.execution_eligible && d.status === 'executed').length;
    const fallbackOpen = new Set(
      items
        .filter(d => d.decision_type === 'holding_advice' && d.linked_position?.status === 'open')
        .map(d => d.linked_position.id)
    ).size;
    const currentOpen = Number.isFinite(Number(summaryMeta?.current_open_positions))
      ? Number(summaryMeta.current_open_positions)
      : fallbackOpen;
    const historicalHolding = items.filter(
      d => d.decision_type === 'holding_advice' && d.linked_position?.status === 'closed'
    ).length;
    $('decisionsSummary').innerHTML = [
      detailMetric('总决策', items.length),
      detailMetric('待执行', pending, pending ? 'red' : ''),
      detailMetric('已执行', executed, executed ? 'green' : ''),
      detailMetric(
        t('trade.field.current_open_label'),
        currentOpen,
        currentOpen ? 'green' : '',
        `${t('trade.detail.historical_holding_advice')} ${historicalHolding} 条（仅记录）`
      ),
    ].join('');
  }

  function decisionFiltered() {
    const status = $('decisionStatusFilter')?.value || 'all';
    const type = $('decisionTypeFilter')?.value || 'all';
    const direction = $('decisionDirectionFilter')?.value || 'all';
    const horizon = $('decisionHorizonFilter')?.value || 'all';
    return decisionsData.filter(d =>
      (status === 'all' || decisionStatusKey(d) === status) &&
      (type === 'all' || d.decision_type === type) &&
      (direction === 'all' || d.direction === direction) &&
      (horizon === 'all' || d.horizon === horizon)
    );
  }

  function compactDecisionRow(d) {
    const conf = Math.round(Number(d.confidence || 0) * 100);
    const direction = d.direction === 'long' ? '做多' : '做空';
    const type = d.decision_type === 'recommendation' ? '推荐开仓' : '持仓建议';
    const status = decisionDisplayStatus(d);
    const statusClass = decisionDisplayStatusClass(d);
    const horizonMap = {daily:'日内', '3day':'3日', weekly:'周内', monthly:'月内'};
    const action = {open:'开仓', close:'平仓', hold:'持有', trim:'减仓'}[d.action] || d.action || '—';
    const reason = escapeHtml(d.reasoning || '—');
    const news = (d.supporting_news_ids || []).map(id => `<button class="badge" style="background:var(--blue-subtle);color:var(--blue);cursor:pointer;margin-right:4px;" data-news-id="${escapeHtml(id)}">#${escapeHtml(id)}</button>`).join('');
    const detail = `<div><strong>AI 推理：</strong>${reason}</div>
      ${d.supporting_themes?.length ? `<div><strong>支持主题：</strong>${d.supporting_themes.map(escapeHtml).join(' · ')}</div>` : ''}
      ${d.risks?.length ? `<div style="color:var(--red);"><strong>风险：</strong>${d.risks.map(escapeHtml).join(' · ')}</div>` : ''}
      ${news ? `<div><strong style="color:var(--blue);">📰 新闻：</strong>${news}</div>` : ''}
      <div><strong>候选池：</strong>${d.universe_size ?? '—'} 个${d.candidate_tickers?.length ? ` · ${d.candidate_tickers.slice(0, 5).map(escapeHtml).join(', ')}${d.candidate_tickers.length > 5 ? ' …' : ''}` : ''}</div>
      ${d.execution_state === 'stale' ? `<div style="color:var(--text-muted);"><strong>执行边界：</strong>历史或重复决策，仅保留审计，不会创建新的模拟持仓。</div>` : ''}
      ${d.execution_error ? `<div style="color:var(--red);"><strong>执行错误：</strong>${escapeHtml(d.execution_error)}</div>` : ''}`;
    return `<div class="data-table-row decision-grid expandable-row">
      <div class="data-table-cell primary">${escapeHtml(d.ticker || '—')}<span class="subline">${type}${d.tv_ticker && d.tv_ticker !== d.ticker ? ` · ${escapeHtml(d.tv_ticker)}` : ''}</span></div>
      <div class="data-table-cell"><span class="badge" style="background:var(--bg-primary);color:var(--text-secondary);">${escapeHtml(action)}</span></div>
      <div class="data-table-cell"><span class="badge ${d.direction === 'long' ? 'long' : 'short'}">${direction}</span></div>
      <div class="data-table-cell mono">${conf}%</div>
      <div class="data-table-cell">${escapeHtml(horizonMap[d.horizon] || d.horizon || '—')}</div>
      <div class="data-table-cell"><span class="badge ${escapeHtml(statusClass)}">${escapeHtml(status)}</span></div>
      <div class="data-table-cell"><strong>${escapeHtml(d.decision_date || '—')}</strong><span class="subline">${fmtDate(d.created_at)}</span></div>
      <div class="expandable-row"><details><summary>${escapeHtml(t('trade.detail.expand_details'))}</summary><div class="expandable-content">${detail}</div></details></div>
    </div>`;
  }

  function renderDecisionTable() {
    const items = decisionFiltered();
    renderDecisionSummary(items);
    $('decisionsCount').textContent = `${items.length} / ${decisionsData.length} 条`;
    $('decisionsList').innerHTML = items.length
      ? `<div class="data-table-head decision-grid"><span>标的 / 类型</span><span>动作</span><span>方向</span><span>信心</span><span>周期</span><span>状态</span><span>日期</span></div>${items.map(compactDecisionRow).join('')}`
      : renderEmpty('🧠', decisionsData.length ? '没有符合筛选条件的决策' : t('trade.empty.no_decisions'));
    bindNewsLinks($('decisionsList'));
  }

  async function loadDecisions() {
    const loading = $('decisionsLoading');
    loading.style.display = 'block';
    try {
      const j = await (await fetch('/api/trade/decisions?limit=80')).json();
      loading.style.display = 'none';
      if (!j.ok) { $('decisionsList').innerHTML = renderEmpty('✗', j.error || '加载失败'); return; }
      decisionsData = Array.isArray(j.decisions) ? j.decisions : [];
      decisionsSummaryMeta = j.summary || null;
      setDetailOptions('decisionStatusFilter', decisionsData.map(decisionStatusKey), {
        pending:'待执行', stale_pending: t('trade.field.stale_pending'), executed:'已执行', skipped:'已跳过', failed:'执行失败', cancelled:'已取消',
        holding_observing: t('trade.field.holding_observing'),
        holding_closed: t('trade.field.holding_closed'),
        holding_unlinked: t('trade.field.holding_unlinked'),
      });
      setDetailOptions('decisionTypeFilter', decisionsData.map(d => d.decision_type), {recommendation:'推荐开仓', holding_advice:'持仓建议'});
      setDetailOptions('decisionDirectionFilter', decisionsData.map(d => d.direction), {long:'做多', short:'做空'});
      setDetailOptions('decisionHorizonFilter', decisionsData.map(d => d.horizon), {daily:'日内', '3day':'3日', weekly:'周内', monthly:'月内'});
      ['decisionStatusFilter', 'decisionTypeFilter', 'decisionDirectionFilter', 'decisionHorizonFilter'].forEach(id => bindDetailFilter(id, renderDecisionTable));
      renderDecisionTable();
    } catch (e) {
      loading.style.display = 'none';
      $('decisionsList').innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderPositionSummary(items = positionsData) {
    const open = items.filter(p => p.current_status === 'open');
    const closed = items.filter(p => p.current_status === 'closed');
    const exposure = open.reduce((sum, p) => sum + Number(p.quantity_usd || 0), 0);
    $('positionsSummary').innerHTML = [detailMetric('全部记录', items.length), detailMetric('当前持仓', open.length, open.length ? 'green' : ''), detailMetric('已平仓', closed.length), detailMetric('当前敞口', fmtMoney(exposure))].join('');
  }

  function compactPositionRow(p) {
    const open = p.current_status === 'open';
    const pnl = open ? Number(p.unrealized_pnl || 0) : Number(p.realized_pnl || 0);
    const pct = open ? Number(p.unrealized_pnl_pct || 0) : Number(p.realized_pnl_pct || 0);
    const pnlClass = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');
    const price = open ? (p.current_price ? fmtMoney(p.current_price) : '—') : fmtMoney(p.exit_price || 0);
    const status = open ? '<span class="badge open">持仓中</span>' : '<span class="badge closed">已平仓</span>';
    const close = open ? `<button class="btn danger" data-close-position="${p.id}">手动平仓</button>` : '';
    const source = p.simulation_source === 'decision_execution'
      ? `决策 #${p.decision_id ?? '—'} · ${p.source_decision_date || '—'}`
      : '历史/手工记录，不作为新模拟输入';
    return `<div class="data-table-row position-grid expandable-row">
      <div class="data-table-cell primary">${escapeHtml(p.ticker || '—')}<span class="subline">${escapeHtml(source)}</span></div>
      <div class="data-table-cell"><span class="badge ${p.direction === 'long' ? 'long' : 'short'}">${p.direction === 'long' ? '做多' : '做空'}</span></div>
      <div class="data-table-cell">${status}</div>
      <div class="data-table-cell mono">${fmtMoney(p.quantity_usd || 0)}</div>
      <div class="data-table-cell mono">${fmtMoney(p.entry_price || 0)}<span class="subline">${escapeHtml(p.entry_date || '—')}</span></div>
      <div class="data-table-cell mono">${price}<span class="subline">${open ? '实时价格' : escapeHtml(p.exit_date || '—')}</span></div>
      <div class="data-table-cell ${pnlClass}">${fmtMoney(pnl)}<span class="subline">${pct > 0 ? '+' : ''}${pct.toFixed(1)}%</span><div class="inline-actions">${close}</div></div>
      <div class="expandable-row"><details><summary>${escapeHtml(t('trade.detail.expand_details'))}</summary><div class="expandable-content"><div><strong>来源：</strong>${escapeHtml(source)}</div><div><strong>决策状态：</strong>${escapeHtml(p.source_decision_status || '无关联决策')}</div><div><strong>离场原因：</strong>${escapeHtml(p.exit_reason || '尚未平仓')}</div><div><strong>持有天数：</strong>${p.days_held ?? '—'}</div></div></details></div>
    </div>`;
  }

  function renderPositionTable() {
    const status = $('positionStatusFilter')?.value || 'all';
    const direction = $('positionDirectionFilter')?.value || 'all';
    const items = positionsData.filter(p => (status === 'all' || p.current_status === status) && (direction === 'all' || p.direction === direction));
    renderPositionSummary(items);
    $('positionsCount').textContent = `${items.length} / ${positionsData.length} 条`;
    $('positionsList').innerHTML = items.length
      ? `<div class="data-table-head position-grid"><span>标的</span><span>方向</span><span>状态</span><span>仓位</span><span>入场</span><span>当前/离场</span><span>P&L / 操作</span></div>${items.map(compactPositionRow).join('')}`
      : renderEmpty('💼', positionsData.length ? '没有符合筛选条件的持仓' : t('trade.empty.no_positions'));
    $('positionsList').querySelectorAll('[data-close-position]').forEach(btn => btn.addEventListener('click', () => onManualClose(parseInt(btn.dataset.closePosition, 10))));
  }

  async function loadPositions() {
    const loading = $('positionsLoading');
    loading.style.display = 'block';
    try {
      const j = await (await fetch('/api/trade/positions?status=open&limit=100')).json();
      loading.style.display = 'none';
      if (!j.ok) { $('positionsList').innerHTML = renderEmpty('✗', j.error || '加载失败'); return; }
      positionsData = Array.isArray(j.positions) ? j.positions : [];
      setDetailOptions('positionStatusFilter', positionsData.map(p => p.current_status), {open:'持仓中', closed:'已平仓'});
      setDetailOptions('positionDirectionFilter', positionsData.map(p => p.direction), {long:'做多', short:'做空'});
      bindDetailFilter('positionStatusFilter', renderPositionTable);
      bindDetailFilter('positionDirectionFilter', renderPositionTable);
      renderPositionTable();
    } catch (e) {
      loading.style.display = 'none';
      $('positionsList').innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderHistorySummary(items = historyData) {
    const wins = items.filter(h => Number(h.realized_pnl || 0) > 0).length;
    const pnl = items.reduce((sum, h) => sum + Number(h.realized_pnl || 0), 0);
    const held = items.length ? items.reduce((sum, h) => sum + Number(h.held_days || 0), 0) / items.length : 0;
    $('historySummary').innerHTML = [detailMetric('成交笔数', items.length), detailMetric('胜率', items.length ? `${Math.round(wins / items.length * 100)}%` : '—'), detailMetric('累计 P&L', fmtMoney(pnl), pnl > 0 ? 'green' : (pnl < 0 ? 'red' : '')), detailMetric('平均持有', items.length ? `${held.toFixed(1)} 天` : '—')].join('');
  }

  function compactHistoryRow(h) {
    const pnl = Number(h.realized_pnl || 0);
    const pct = Number(h.realized_pnl_pct || 0);
    const pnlClass = pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '');
    const detail = [
      h.summary ? `<div><strong>总结：</strong>${escapeHtml(h.summary)}</div>` : '',
      h.key_turning_point ? `<div style="color:var(--yellow);"><strong>⚡ 转折点：</strong>${escapeHtml(h.key_turning_point)}</div>` : '',
      h.what_worked?.length ? `<div style="color:var(--green);"><strong>✓ 做对了：</strong>${h.what_worked.map(escapeHtml).join(' · ')}</div>` : '',
      h.what_didnt?.length ? `<div style="color:var(--red);"><strong>✗ 没做好：</strong>${h.what_didnt.map(escapeHtml).join(' · ')}</div>` : '',
      h.tags?.length ? `<div><strong>标签：</strong>${h.tags.map(escapeHtml).join(' · ')}</div>` : '',
    ].filter(Boolean).join('') || '<div>暂无 AI 总结</div>';
    return `<div class="data-table-row history-grid expandable-row">
      <div class="data-table-cell primary">${escapeHtml(h.ticker || '—')}<span class="subline">position #${escapeHtml(h.position_id ?? '—')}</span></div>
      <div class="data-table-cell"><span class="badge ${h.direction === 'long' ? 'long' : 'short'}">${h.direction === 'long' ? '做多' : '做空'}</span></div>
      <div class="data-table-cell mono">${fmtMoney(h.entry_price || 0)} → ${fmtMoney(h.exit_price || 0)}<span class="subline">${escapeHtml(h.entry_date || '—')} → ${escapeHtml(h.exit_date || '—')}</span></div>
      <div class="data-table-cell">${escapeHtml(h.held_days ?? '—')}d</div>
      <div class="data-table-cell ${pnlClass}">${fmtMoney(pnl)}<span class="subline">${pct > 0 ? '+' : ''}${pct.toFixed(1)}%</span></div>
      <div class="data-table-cell">${h.summary ? '<span class="badge executed">已总结</span>' : '<span class="badge pending">待总结</span>'}</div>
      <div class="expandable-row"><details><summary>${escapeHtml(t('trade.detail.expand_details'))}</summary><div class="expandable-content">${detail}</div></details></div>
    </div>`;
  }

  function renderHistoryTable() {
    const result = $('historyResultFilter')?.value || 'all';
    const summary = $('historySummaryFilter')?.value || 'all';
    const items = historyData.filter(h => {
      const pnl = Number(h.realized_pnl || 0);
      const resultState = pnl > 0 ? 'win' : (pnl < 0 ? 'loss' : 'flat');
      const summaryState = h.summary ? 'summarized' : 'pending';
      return (result === 'all' || result === resultState) && (summary === 'all' || summary === summaryState);
    });
    renderHistorySummary(items);
    $('historyCount').textContent = `${items.length} / ${historyData.length} 条`;
    $('historyList').innerHTML = items.length
      ? `<div class="data-table-head history-grid"><span>标的</span><span>方向</span><span>入场 → 离场</span><span>持有</span><span>收益</span><span>总结</span></div>${items.map(compactHistoryRow).join('')}`
      : renderEmpty('📜', historyData.length ? '没有符合筛选条件的历史交易' : t('trade.empty.no_history'));
  }

  async function loadHistory() {
    const loading = $('historyLoading');
    loading.style.display = 'block';
    try {
      const j = await (await fetch('/api/trade/history?limit=50')).json();
      loading.style.display = 'none';
      if (!j.ok) { $('historyList').innerHTML = renderEmpty('✗', j.error || '加载失败'); return; }
      historyData = Array.isArray(j.history) ? j.history : [];
      setDetailOptions('historyResultFilter', historyData.map(h => Number(h.realized_pnl || 0) > 0 ? 'win' : (Number(h.realized_pnl || 0) < 0 ? 'loss' : 'flat')), {win:'盈利', loss:'亏损', flat:'持平'});
      setDetailOptions('historySummaryFilter', historyData.map(h => h.summary ? 'summarized' : 'pending'), {summarized:'已总结', pending:'待总结'});
      bindDetailFilter('historyResultFilter', renderHistoryTable);
      bindDetailFilter('historySummaryFilter', renderHistoryTable);
      renderHistoryTable();
    } catch (e) {
      loading.style.display = 'none';
      $('historyList').innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
  }

  function renderReflectionSummary(items = reflectionsData) {
    const latest = items[0] || {};
    const avg = Number(latest.avg_pnl || 0);
    $('reflectionSummary').innerHTML = [detailMetric('反思次数', items.length), detailMetric('最近胜率', items.length ? `${Math.round(Number(latest.win_rate || 0) * 100)}%` : '—'), detailMetric('最近均 P&L', items.length ? fmtMoney(avg) : '—', avg > 0 ? 'green' : (avg < 0 ? 'red' : '')), detailMetric('最近应用', items.length ? `${Number(latest.applied_count || 0)} 次` : '—')].join('');
  }

  function compactReflectionRow(s) {
    const avg = Number(s.avg_pnl || 0);
    const patterns = Object.entries(s.confidence_in_patterns || {}).sort((a, b) => b[1] - a[1]).map(([tag, score]) => `${escapeHtml(tag)} ${(Number(score) * 100).toFixed(0)}%`).join(' · ');
    const adjustments = (s.adjustments || []).map(a => `<div>${escapeHtml(a.type || '')} · ${escapeHtml(a.tag || '—')} · w=${Number(a.weight || 0).toFixed(2)} · ${escapeHtml(a.description || '')}</div>`).join('') || '（无调整）';
    return `<div class="data-table-row reflection-grid expandable-row">
      <div class="data-table-cell primary">${escapeHtml(s.adjustment_date || '—')}</div><div class="data-table-cell">${escapeHtml(s.total_trades ?? '—')} 笔</div><div class="data-table-cell">${Math.round(Number(s.win_rate || 0) * 100)}%</div><div class="data-table-cell ${avg > 0 ? 'pnl-up' : (avg < 0 ? 'pnl-down' : '')}">${fmtMoney(avg)}<span class="subline">均值</span></div><div class="data-table-cell"><span class="subline">最佳 ${escapeHtml(s.best_tag || '—')}</span><span class="subline">最差 ${escapeHtml(s.worst_tag || '—')}</span></div>
      <div class="expandable-row"><details><summary>${escapeHtml(t('trade.detail.expand_details'))}</summary><div class="expandable-content"><div><strong>调整建议：</strong>${adjustments}</div>${patterns ? `<div><strong>模式信心：</strong>${patterns}</div>` : ''}${s.reasoning ? `<div><strong>反思：</strong>${escapeHtml(s.reasoning)}</div>` : ''}</div></details></div>
    </div>`;
  }

  function renderPerformanceTable(items, kind) {
    if (!items?.length) return renderEmpty('📊', '暂无成交');
    return `<div class="data-table performance-table"><div class="data-table-head performance-grid"><span>${kind === 'ticker' ? 'Ticker' : 'Horizon'}</span><span>交易笔数</span><span>胜率</span><span>累计 P&L</span><span>平均持有</span></div>${items.map(it => { const pnl = Number(it.total_pnl || 0); const wr = it.total ? Math.round(Number(it.wins || 0) / it.total * 100) : 0; return `<div class="data-table-row performance-grid"><div class="data-table-cell primary">${escapeHtml(kind === 'ticker' ? it.ticker : it.horizon)}<span class="subline">${it.direction ? escapeHtml(it.direction.toUpperCase()) : ''}</span></div><div class="data-table-cell">${it.total} 笔</div><div class="data-table-cell">${wr}%<span class="subline">盈 ${it.wins} / 亏 ${it.losses}</span></div><div class="data-table-cell ${pnl > 0 ? 'pnl-up' : (pnl < 0 ? 'pnl-down' : '')}">${fmtMoney(pnl)}<span class="subline">均 ${fmtMoney(it.avg_pnl || 0)}</span></div><div class="data-table-cell">${Number(it.avg_held_days || 0).toFixed(1)} 天<span class="subline">均 ${Number(it.avg_pnl_pct || 0) > 0 ? '+' : ''}${Number(it.avg_pnl_pct || 0).toFixed(1)}%</span></div></div>`; }).join('')}</div>`;
  }

  async function loadReflection() {
    const loading = $('reflectionLoading');
    loading.style.display = 'block';
    try {
      const j = await (await fetch('/api/trade/reflections?limit=20')).json();
      loading.style.display = 'none';
      if (!j.ok) { $('reflectionList').innerHTML = renderEmpty('✗', j.error || '加载失败'); }
      else {
        reflectionsData = Array.isArray(j.reflections) ? j.reflections : [];
        renderReflectionSummary(reflectionsData);
        $('reflectionList').innerHTML = reflectionsData.length ? `<div class="data-table-head reflection-grid"><span>日期</span><span>交易</span><span>胜率</span><span>平均 P&L</span><span>最佳 / 最差</span></div>${reflectionsData.map(compactReflectionRow).join('')}` : renderEmpty('🪞', t('trade.empty.no_reflection'));
      }
    } catch (e) {
      loading.style.display = 'none';
      $('reflectionList').innerHTML = renderEmpty('✗', '加载失败: ' + e.message);
    }
    await loadPerformanceTables();
  }

  async function loadPerformanceTables() {
    const ticker = $('byTickerTable');
    const horizon = $('byHorizonTable');
    try {
      const j = await (await fetch('/api/trade/by_ticker')).json();
      ticker.innerHTML = j.ok ? renderPerformanceTable(j.items || [], 'ticker') : renderEmpty('✗', j.error || '加载失败');
    } catch (e) { ticker.innerHTML = renderEmpty('✗', e.message); }
    try {
      const j = await (await fetch('/api/trade/by_horizon')).json();
      horizon.innerHTML = j.ok ? renderPerformanceTable(j.items || [], 'horizon') : renderEmpty('✗', j.error || '加载失败');
    } catch (e) { horizon.innerHTML = renderEmpty('✗', e.message); }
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
