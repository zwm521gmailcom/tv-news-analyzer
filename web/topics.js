/* 话题分类页（T4）。
 *
 * 目的：让原先被推演忽略的 97% 事件可见、可浏览。
 * gist 是模型产出，一律 escapeHtml 后再渲染。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { topic: '', limit: 200 };

  const TOPIC_LABEL = {
    crypto: '加密', central_bank: '央行', commodity: '商品',
    macro_policy: '宏观', geopolitics: '地缘', market_move: '行情',
    regulatory: '监管', corporate: '公司', technology: '科技', other: '其他',
  };
  const NATURE_LABEL = {
    fact: '事实', expectation: '预期', opinion: '观点',
    recap: '复盘', notice: '公告',
  };
  const SOURCE_LABEL = { deterministic: '规则', llm: '模型', rag_cache: '复用' };

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function topicName(t) { return TOPIC_LABEL[t] || t; }

  function renderDist(data) {
    const el = $('dist');
    if (!data.topics.length) {
      el.innerHTML = '<div class="state">暂无分类数据。</div>';
      return;
    }
    const max = Math.max(...data.topics.map((t) => t.count));
    el.innerHTML = data.topics.map((t) => {
      const width = Math.round((t.count / max) * 100);
      const active = state.topic === t.topic ? ' active' : '';
      return `<div class="dist-row${active}" data-topic="${escapeHtml(t.topic)}">
        <span class="dist-name">${escapeHtml(topicName(t.topic))}</span>
        <span class="dist-bar"><span class="dist-fill" style="width:${width}%"></span></span>
        <span class="dist-num">${t.count} · ${(t.share * 100).toFixed(1)}%</span>
      </div>`;
    }).join('');

    el.querySelectorAll('.dist-row').forEach((row) => {
      row.addEventListener('click', () => {
        state.topic = row.getAttribute('data-topic');
        $('topic-select').value = state.topic;
        load();
      });
    });

    const sel = $('topic-select');
    sel.innerHTML = '<option value="">全部话题</option>' + data.topics.map((t) =>
      `<option value="${escapeHtml(t.topic)}">${escapeHtml(topicName(t.topic))} (${t.count})</option>`
    ).join('');
    sel.value = state.topic;
  }

  function renderEvents(data) {
    const el = $('content');
    if (!data.events.length) {
      el.innerHTML = '<div class="state">该话题下暂无事件。</div>';
      return;
    }
    el.innerHTML = data.events.map((e) => {
      // gist is the point of this page; fall back so a missing one is obvious.
      const gist = e.gist || '（暂无提炼）';
      const src = SOURCE_LABEL[e.source] || e.source;
      const cls = e.source === 'llm' ? 'llm' : e.source === 'rag_cache' ? 'rag' : '';
      return `<div class="ev t-${escapeHtml(e.topic)}">
        <div class="ev-body">
          <div class="ev-gist">${escapeHtml(gist)}</div>
          <div class="ev-title">${escapeHtml(e.title || e.event_id)}</div>
          <div class="ev-meta">
            <span class="tag">${escapeHtml(topicName(e.topic))}</span>
            <span class="tag">${escapeHtml(NATURE_LABEL[e.nature] || e.nature || '—')}</span>
            ${e.region ? `<span class="tag">${escapeHtml(e.region)}</span>` : ''}
            <span class="tag ${cls}">${escapeHtml(src)}</span>
          </div>
        </div>
      </div>`;
    }).join('');
  }

  async function load() {
    const params = new URLSearchParams({ limit: String(state.limit) });
    if (state.topic) params.set('topic', state.topic);
    try {
      const [distRes, evRes] = await Promise.all([
        fetch('/api/topics/summary', { cache: 'no-store' }),
        fetch(`/api/topics/events?${params.toString()}`, { cache: 'no-store' }),
      ]);
      if (!distRes.ok || !evRes.ok) throw new Error('HTTP error');
      const dist = await distRes.json();
      const evs = await evRes.json();
      renderDist(dist);
      renderEvents(evs);
      $('summary').textContent = `${evs.count} 个事件 / 共 ${dist.total} 个已分类`;
    } catch (e) {
      $('content').innerHTML = `<div class="state error">加载失败：${escapeHtml(e.message)}</div>`;
      $('summary').textContent = '—';
    }
  }

  function bind() {
    $('topic-select').addEventListener('change', (e) => {
      state.topic = e.target.value;
      load();
    });
    $('reset-btn').addEventListener('click', () => {
      state.topic = '';
      $('topic-select').value = '';
      load();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { bind(); load(); });
  } else { bind(); load(); }
})();