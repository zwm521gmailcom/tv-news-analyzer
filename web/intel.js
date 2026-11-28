/* 情报推演页（P3）。
 *
 * 模型产出一律视为不可信文本：全部经 escapeHtml 再渲染。
 * 每个论断必须能点开真实新闻核对，每个情景必须同时显示触发条件与反证信号——
 * 只展示「会怎样」而不展示「怎样算错」就退化成了不可证伪的预测。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { status: '' };

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  const STATUS_LABEL = { emerging: '初现', developing: '发展中', resolving: '收敛中', dormant: '沉寂' };
  const KIND_LABEL = { trigger: '触发', mechanism: '机制', impact: '影响', second_order: '二阶' };
  const OUTCOME_LABEL = { pending: '待验证', confirmed: '已证实', refuted: '已推翻', expired: '已过期' };
  const TOPIC_LABEL = { crypto: '加密', central_bank: '央行', commodity: '商品',
    macro_policy: '宏观', geopolitics: '地缘', market_move: '行情',
    regulatory: '监管', corporate: '公司', technology: '科技', other: '其他' };

  function fmtTime(ts) {
    if (!ts) return '';
    return new Date(ts * 1000).toLocaleString('zh-CN',
      { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hour12: false });
  }

  function renderEvidence(link) {
    const items = link.evidence || [];
    if (!items.length) {
      // Fall back to raw ids so a claim is never shown without a traceable ref.
      return (link.evidence_news_ids || []).map((id) =>
        `<span class="ev-ref">${escapeHtml(id)}</span>`).join('');
    }
    return items.map((e) => {
      const label = `${fmtTime(e.published)} ${(e.title || '').slice(0, 28)}`;
      const href = `/api/news?hours=720&limit=200#${encodeURIComponent(e.id)}`;
      return `<a class="ev-ref" href="${escapeHtml(href)}" title="${escapeHtml(e.title || '')}">${escapeHtml(label)}</a>`;
    }).join('');
  }

  function renderLink(link) {
    const conf = typeof link.confidence === 'number'
      ? `<span class="confidence">置信 ${Math.round(link.confidence * 100)}%</span>` : '';
    return `<div class="link kind-${escapeHtml(link.kind)}">
      <span class="link-seq">${escapeHtml(link.seq)}</span>
      <div class="link-body">
        <div class="link-kind">${escapeHtml(KIND_LABEL[link.kind] || link.kind)} ${conf}</div>
        <div class="link-claim">${escapeHtml(link.claim)}</div>
        <div class="evidence">${renderEvidence(link)}</div>
      </div>
    </div>`;
  }

  function renderScenario(sc) {
    const pct = Math.round((sc.probability || 0) * 100);
    const triggers = (sc.trigger_conditions || []).map((c) => `<li>${escapeHtml(c)}</li>`).join('');
    const falsifiers = (sc.falsifiers || []).map((c) => `<li>${escapeHtml(c)}</li>`).join('');
    const outcome = sc.outcome || 'pending';
    const note = sc.outcome_note ? `<div class="due">${escapeHtml(sc.outcome_note)}</div>` : '';
    return `<div class="scenario">
      <div class="scenario-head">
        <span class="scenario-label">${escapeHtml(sc.label)}</span>
        <span class="prob">${pct}%</span>
      </div>
      <div class="prob-bar"><div class="prob-fill" style="width:${pct}%"></div></div>
      <div class="scenario-narrative">${escapeHtml(sc.narrative)}</div>
      <div class="cond-group">
        <div class="cond-title">触发条件</div>
        <ul class="cond-list">${triggers}</ul>
      </div>
      <div class="cond-group">
        <div class="cond-title">反证信号</div>
        <ul class="cond-list falsify">${falsifiers}</ul>
      </div>
      <div class="due">验证日 ${escapeHtml(sc.due_date)}
        <span class="outcome ${escapeHtml(outcome)}">${escapeHtml(OUTCOME_LABEL[outcome] || outcome)}</span>
      </div>
      ${note}
    </div>`;
  }

  function renderThread(th) {
    const symbols = (th.affected_symbols || []).map((s) => {
      const dir = s.direction === 'up' ? 'up' : s.direction === 'down' ? 'down' : '';
      const arrow = s.direction === 'up' ? '↑' : s.direction === 'down' ? '↓' : '';
      const ch = s.channel ? ` · ${s.channel}` : '';
      return `<span class="sym ${dir}" title="${escapeHtml(ch)}">${escapeHtml(s.symbol)}${arrow}</span>`;
    }).join('');
    const watch = (th.watch_points || []).length
      ? `<div class="watch"><strong>观察点：</strong>${escapeHtml((th.watch_points || []).join('；'))}</div>` : '';
    const chain = (th.links || []).map(renderLink).join('');
    const scenarios = (th.scenarios || []).map(renderScenario).join('');
    const linkCount = (th.links || []).length;
    const scenCount = (th.scenarios || []).length;

    // 折叠：默认只留标题+摘要。展开后内部「因果链」「情景」仍是二级折叠，
    // 避免一次铺开几百行。
    return `<article class="thread" data-thread="${escapeHtml(th.thread_id || '')}">
      <div class="thread-head" data-toggle="thread" role="button" tabindex="0">
        <span class="caret">▸</span>
        <span class="thread-title">${escapeHtml(th.title)}</span>
        <span class="badge ${escapeHtml(th.status)}">${escapeHtml(STATUS_LABEL[th.status] || th.status)}</span>
        <span class="badge">${linkCount} 环节 · ${scenCount} 情景</span>
        <span class="badge">${escapeHtml(fmtTime(th.updated_at))}</span>
      </div>
      <div class="thread-summary">${escapeHtml(th.summary)}</div>
      <div class="thread-body">
        <div class="section-label">传导机制</div>
        <div class="mechanism">${escapeHtml(th.mechanism)}</div>
        ${symbols ? `<div class="symbols">${symbols}</div>` : ''}
        <div class="section-label foldable" data-toggle="chain" role="button" tabindex="0">
          <span class="caret">▸</span>因果链 <span class="fold-count">${linkCount}</span>
        </div>
        <div class="chain fold-target">${chain}</div>
        <div class="section-label foldable" data-toggle="scenarios" role="button" tabindex="0">
          <span class="caret">▸</span>情景分歧 <span class="fold-count">${scenCount}</span>
        </div>
        <div class="scenarios fold-target">${scenarios}</div>
        ${watch}
      </div>
    </article>`;
  }

  function render(data) {
    const threads = data.threads || [];
    if (!threads.length) {
      $('content').innerHTML = '<div class="state">暂无叙事线。运行 <code>scripts/run_intel_cycle.py run</code> 生成。</div>';
      $('summary').textContent = '0 条';
      $('notice').innerHTML = '';
      return;
    }
    $('content').innerHTML = threads.map(renderThread).join('');
    const links = threads.reduce((n, t) => n + (t.links || []).length, 0);
    const scs = threads.reduce((n, t) => n + (t.scenarios || []).length, 0);
    $('summary').textContent = `${threads.length} 条叙事 / ${links} 环节 / ${scs} 情景`;

    // Stale evidence must be visible: conclusions then describe history, not now.
    const stale = threads.some((t) => t.data_gap && t.data_gap.is_stale);
    $('notice').innerHTML = stale
      ? '<div class="notice">证据已陈旧：以下结论只作历史机制解释，不代表当前状态。</div>' : '';
  }

  // 背景区：同期还有哪些事件。加载失败绝不能阻塞主视图。
  async function loadBackground() {
    const el = $('background-list');
    if (!el) return;
    try {
      const r = await fetch('/api/intel/background?limit=24', { cache: 'no-store' });
      if (!r.ok) return;
      const d = await r.json();
      if (!d.ok || !(d.events || []).length) { el.innerHTML = ''; return; }
      el.innerHTML = d.events.map((e) => `
        <div class="bg-item">
          <span class="bg-topic">${escapeHtml(TOPIC_LABEL[e.topic] || e.topic)}</span>
          <span class="bg-gist">${escapeHtml(e.gist || e.title || '')}</span>
        </div>`).join('');
    } catch (e) { /* supplementary panel; never block the main view */ }
  }

  async function loadReview() {
    try {
      const r = await fetch('/api/intel/review', { cache: 'no-store' });
      if (!r.ok) return;
      const d = await r.json();
      if (!d.ok) return;
      const c = d.counts || {};
      const el = $('review-summary');
      if (el) {
        el.textContent = `待验证 ${c.pending || 0} · 已证实 ${c.confirmed || 0}`
          + ` · 已推翻 ${c.refuted || 0} · 已过期 ${c.expired || 0}`;
      }
    } catch (e) { /* review panel is supplementary; never block the main view */ }
  }

  async function load() {
    const params = new URLSearchParams();
    if (state.status) params.set('status', state.status);
    try {
      const r = await fetch(`/api/intel/threads?${params.toString()}`, { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      if (!data.ok) throw new Error(data.error || '加载失败');
      render(data);
    } catch (e) {
      $('content').innerHTML = `<div class="state error">加载失败：${escapeHtml(e.message)}</div>`;
      $('summary').textContent = '—';
    }
  }

  function bind() {
    $('status-select').addEventListener('change', (e) => {
      state.status = e.target.value; load();
    });

    // 事件委托：内容会重新渲染，绑定在容器上更稳。
    document.addEventListener('click', (e) => {
      const trigger = e.target.closest('[data-toggle]');
      if (!trigger) return;
      const kind = trigger.dataset.toggle;
      if (kind === 'thread') {
        trigger.closest('.thread').classList.toggle('open');
      } else {
        // 二级折叠：只影响自己那一节
        trigger.classList.toggle('open');
        const target = trigger.nextElementSibling;
        if (target) target.classList.toggle('open');
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter' && e.key !== ' ') return;
      const trigger = e.target.closest && e.target.closest('[data-toggle]');
      if (!trigger) return;
      e.preventDefault();
      trigger.click();
    });

    const expandAll = $('expand-all');
    if (expandAll) {
      expandAll.addEventListener('click', () => {
        const open = expandAll.classList.toggle('active');
        expandAll.textContent = open ? '全部收起' : '全部展开';
        document.querySelectorAll('.thread').forEach((el) => el.classList.toggle('open', open));
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { bind(); load(); loadReview(); loadBackground(); });
  } else { bind(); load(); loadReview(); loadBackground(); }
})();