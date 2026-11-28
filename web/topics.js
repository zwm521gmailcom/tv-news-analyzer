/* 话题分类页（T4，重做）。
 *
 * 设计原则：统计数字本身没有信息量。用户想知道「这类里都有什么」，
 * 所以每个话题卡片直接显示几条真实内容，点开看全部。
 * gist 是模型产出，标题是新闻原文，一律 escapeHtml。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { topic: '', summary: [], digestWindow: 6 };

  const TOPIC = {
    crypto: { label: '加密', color: '#f7931a' },
    market_move: { label: '行情', color: '#a78bfa' },
    commodity: { label: '商品', color: '#ffb454' },
    macro_policy: { label: '宏观', color: '#2ecc71' },
    central_bank: { label: '央行', color: '#4c8dff' },
    geopolitics: { label: '地缘', color: '#ff6b6b' },
    corporate: { label: '公司', color: '#4dd0e1' },
    technology: { label: '科技', color: '#38bdf8' },
    regulatory: { label: '监管', color: '#94a3b8' },
    other: { label: '其他', color: '#6b7690' },
  };
  const SOURCE_LABEL = { deterministic: '规则', llm: '模型', rag_cache: '复用' };

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function meta_(t) { return TOPIC[t] || { label: t, color: '#6b7690' }; }

  function sampleText(s) {
    // gist is the提炼; title is the original. Prefer gist, always have one.
    return (s.gist || '').trim() || (s.title || '').trim();
  }

  function renderGrid(data) {
    const el = $('grid');
    if (!data.topics.length) {
      el.innerHTML = '<div class="state">暂无分类数据。</div>';
      return;
    }
    const max = Math.max(...data.topics.map((t) => t.count));

    el.innerHTML = data.topics.map((t) => {
      const m = meta_(t.topic);
      // Topics classified by rules carry no gist; show titles so the card
      // still tells the reader what is inside.
      const samples = (t.samples || []).map((s) => sampleText(s)).filter(Boolean);
      const rows = samples.length
        ? samples.map((text) => `<div class="sample">${escapeHtml(text)}</div>`).join('')
        : '<div class="sample muted">（暂无可读内容）</div>';
      const width = Math.round((t.count / max) * 100);
      return `<article class="card" data-topic="${escapeHtml(t.topic)}">
        <div class="card-head">
          <span class="card-dot" style="background:${m.color}"></span>
          <span class="card-title">${escapeHtml(m.label)}</span>
          <span class="card-count">${t.count} 条 · ${(t.share * 100).toFixed(1)}%</span>
        </div>
        <div class="samples">${rows}</div>
        <div class="card-foot">
          <span class="bar"><span class="bar-fill" style="width:${width}%"></span></span>
          <span class="card-more">查看全部 →</span>
        </div>
      </article>`;
    }).join('');

    el.querySelectorAll('.card').forEach((card) => {
      card.addEventListener('click', () => openTopic(card.getAttribute('data-topic')));
    });
  }

  function renderDetail(data) {
    const m = meta_(data.topic);
    $('detail-title').textContent = m.label;
    $('detail-count').textContent = `${data.count} 条`;

    if (!data.events.length) {
      $('detail-list').innerHTML = '<div class="state">该话题下暂无事件。</div>';
      return;
    }
    const byDay = {};
    for (const e of data.events) {
      (byDay[e.day || '—'] = byDay[e.day || '—'] || []).push(e);
    }
    const days = Object.keys(byDay).sort().reverse();

    $('detail-list').innerHTML = days.map((day) => {
      const items = byDay[day].map((e) => {
        const line = escapeHtml(e.display || '（暂无内容）');
        const title = e.title && e.display !== e.title
          ? `<div class="ev-title">${escapeHtml(e.title)}</div>` : '';
        const src = SOURCE_LABEL[e.source] || e.source;
        const cls = e.source === 'llm' ? 'llm' : '';
        return `<div class="ev" style="border-left-color:${m.color}">
          <div class="ev-body">
            <div class="ev-line">${line}</div>
            ${title}
          </div>
          <span class="tag ${cls}">${escapeHtml(src)}</span>
        </div>`;
      }).join('');
      return `<section class="day-group">
        <div class="day-head">${escapeHtml(day)} · ${byDay[day].length} 条</div>
        ${items}
      </section>`;
    }).join('');
  }

  function renderDigest(data) {
    const el = $('digest-list');
    const meta = $('digest-meta');
    if (!data.digests || !data.digests.length) {
      el.innerHTML = '<div class="state">暂无简介。分类循环每 2 小时生成一次。</div>';
      if (meta) meta.textContent = '—';
      return;
    }
    if (meta) {
      const when = data.generated_at
        ? new Date(data.generated_at * 1000).toLocaleString('zh-CN',
            { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
              hour: '2-digit', minute: '2-digit', hour12: false })
        : '—';
      meta.textContent = `上次生成 ${when} · 每 2 小时刷新`;
    }
    el.innerHTML = data.digests.map((d) => {
      const m = meta_(d.topic);
      const points = (d.points || []).map((p) => `<li>${escapeHtml(p)}</li>`).join('');
      return `<article class="digest-card" style="border-left-color:${m.color}">
        <div class="digest-row">
          <span class="digest-topic">${escapeHtml(d.label || d.topic)}</span>
          <span class="digest-count">${d.event_count} 条</span>
        </div>
        <div class="digest-headline">${escapeHtml(d.headline)}</div>
        ${points ? `<ul class="digest-points">${points}</ul>` : ''}
      </article>`;
    }).join('');
  }

  async function loadDigest() {
    try {
      const r = await fetch(`/api/topics/digest?window=${state.digestWindow}`,
                            { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      renderDigest(await r.json());
    } catch (e) {
      $('digest-list').innerHTML =
        `<div class="state error">简介加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  async function openTopic(topic) {
    state.topic = topic;
    $('grid-view').style.display = 'none';
    $('detail').classList.add('open');
    $('detail-list').innerHTML = '<div class="state">正在加载…</div>';
    try {
      const r = await fetch(`/api/topics/events?topic=${encodeURIComponent(topic)}&limit=300`,
                            { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      renderDetail(await r.json());
    } catch (e) {
      $('detail-list').innerHTML = `<div class="state error">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  function closeTopic() {
    state.topic = '';
    $('detail').classList.remove('open');
    $('grid-view').style.display = '';
  }

  async function load() {
    try {
      const r = await fetch('/api/topics/summary?preview=2', { cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const data = await r.json();
      if (!data.ok) throw new Error(data.error || '加载失败');
      state.summary = data.topics;
      renderGrid(data);
    } catch (e) {
      $('grid').innerHTML = `<div class="state error">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  function bind() {
    $('back-btn').addEventListener('click', closeTopic);
    document.querySelectorAll('.win-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.digestWindow = parseInt(btn.dataset.window, 10) || 6;
        document.querySelectorAll('.win-btn').forEach((b) =>
          b.classList.toggle('active', b === btn));
        loadDigest();
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { bind(); load(); loadDigest(); });
  } else { bind(); load(); loadDigest(); }
})();