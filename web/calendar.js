/* 重要事项时间表（C1）。
 *
 * 诚实性要求：approx 条目必须显示「约」，needs_review 必须显示「待核实」。
 * 把推导日期呈现成确定日期会误导判断，因此这两个标记不可省略。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const state = { days: 14, category: 'all', region: 'all', verifyOnly: false, includePast: false };

  function escapeHtml(s) {
    if (s == null) return '';
    return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  const REGION_LABEL = { US: '美国', CN: '中国', EU: '欧元区', JP: '日本' };
  const CATEGORY_LABEL = { macro: '宏观数据', policy: '政策', market_ops: '市场操作',
                           corporate: '公司', crypto: '加密' };
  const IMPORTANCE_LABEL = { high: '高', medium: '中', low: '低' };

  function weekdayOf(iso) {
    const d = new Date(iso + 'T00:00:00+08:00');
    return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()];
  }

  function daysUntil(iso, todayIso) {
    const a = new Date(iso + 'T00:00:00+08:00');
    const b = new Date(todayIso + 'T00:00:00+08:00');
    return Math.round((a - b) / 86400000);
  }

  function renderItem(item, todayIso) {
    const tags = [];
    tags.push(`<span class="tag">${escapeHtml(REGION_LABEL[item.region] || item.region || '—')}</span>`);
    tags.push(`<span class="tag">${escapeHtml(CATEGORY_LABEL[item.category] || item.category)}</span>`);
    tags.push(`<span class="tag">重要性 ${escapeHtml(IMPORTANCE_LABEL[item.importance] || item.importance)}</span>`);
    // Approximate dates must never look definite.
    if (item.time_precision === 'approx') {
      tags.push('<span class="tag approx">约</span>');
    } else if (item.time_precision === 'hour') {
      const h = new Date(item.scheduled_at * 1000).toLocaleTimeString('zh-CN',
        { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hour12: false });
      tags.push(`<span class="tag">${escapeHtml(h)}</span>`);
    }
    if (item.needs_review) {
      tags.push(`<span class="tag review" title="日程最后核对于 ${escapeHtml(item.as_of)}">待核实</span>`);
    }
    if (item.is_verification_point) {
      tags.push('<span class="tag verify">验证点</span>');
    }
    if (item.origin === 'news_extracted') {
      tags.push('<span class="tag">新闻抽取</span>');
    }

    // Which narrative disagreement this date settles.
    const related = item.related_thread_ids || [];
    const links = related.length
      ? `<div class="related">${related.map((r) => {
          const pct = typeof r.probability === 'number' ? ` ${Math.round(r.probability * 100)}%` : '';
          const cond = r.condition ? ` — ${r.condition}` : '';
          return `<a class="thread-link" href="/intel#${encodeURIComponent(r.thread_id)}">`
            + `${escapeHtml(r.label || r.thread_id)}${escapeHtml(pct)}</a>`
            + `<span class="rel-cond">${escapeHtml(cond)}</span>`;
        }).join('')}</div>`
      : '';

    const symbols = (item.affected_symbols || []).length
      ? `<div class="symbols">${escapeHtml((item.affected_symbols || []).join(' · '))}</div>` : '';
    const note = item.note ? `<div class="item-note">${escapeHtml(item.note)}</div>` : '';

    return `<div class="item importance-${escapeHtml(item.importance)}">
      <div class="item-body">
        <div class="item-title">${escapeHtml(item.title)}</div>
        <div class="item-meta">${tags.join('')}</div>
        ${note}${symbols}${links}
      </div>
    </div>`;
  }

  function render(data) {
    const content = $('content');
    const groups = data.groups || [];
    if (!groups.length) {
      content.innerHTML = '<div class="state">当前筛选条件下没有日程。</div>';
      $('summary').textContent = '0 条';
      $('notice').innerHTML = '';
      return;
    }

    const html = groups.map((g) => {
      const delta = daysUntil(g.date, data.today);
      const when = delta === 0 ? '今天' : delta === 1 ? '明天'
        : delta > 0 ? `${delta} 天后` : `${-delta} 天前`;
      const rows = g.items.map((i) => renderItem(i, data.today)).join('');
      return `<section class="day-group">
        <div class="day-header">
          <span class="day-date">${escapeHtml(g.date)}</span>
          <span class="day-meta">${escapeHtml(weekdayOf(g.date))}</span>
          <span class="countdown">${escapeHtml(when)}</span>
          <span class="day-meta">${g.items.length} 项</span>
        </div>
        ${rows}
      </section>`;
    }).join('');

    content.innerHTML = html;
    $('summary').textContent = `${data.count} 项 / ${groups.length} 天`;

    const approxCount = (data.items || []).filter((i) => i.time_precision === 'approx').length;
    const reviewCount = (data.items || []).filter((i) => i.needs_review).length;
    const parts = [];
    const rev = data.calendar_review || {};
    if (rev.needs_review) {
      parts.push(`内置日历已 ${rev.days_since_review} 天未核对`
        + `（上次 ${rev.as_of}，建议核对 config/macro_calendar.py）`);
    }
    if (approxCount) {
      parts.push(`${approxCount} 项日期为规律推导（标「约」），非官方确定日`);
    }
    if (reviewCount) parts.push(`${reviewCount} 项日程久未复核（标「待核实」）`);
    $('notice').innerHTML = parts.length
      ? `<div class="notice">${escapeHtml(parts.join('；'))}。</div>` : '';
  }

  async function load() {
    const params = new URLSearchParams({
      days: String(state.days), category: state.category, region: state.region,
    });
    if (state.verifyOnly) params.set('verification_only', '1');
    if (state.includePast) params.set('include_past', '1');
    try {
      const r = await fetch(`/api/calendar?${params.toString()}`, { cache: 'no-store' });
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
    $('days-select').addEventListener('change', (e) => {
      state.days = parseInt(e.target.value, 10) || 14; load();
    });
    $('category-select').addEventListener('change', (e) => {
      state.category = e.target.value; load();
    });
    $('region-select').addEventListener('change', (e) => {
      state.region = e.target.value; load();
    });
    $('verify-toggle').addEventListener('click', (e) => {
      state.verifyOnly = !state.verifyOnly;
      e.target.classList.toggle('active', state.verifyOnly); load();
    });
    $('past-toggle').addEventListener('click', (e) => {
      state.includePast = !state.includePast;
      e.target.classList.toggle('active', state.includePast); load();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => { bind(); load(); });
  } else { bind(); load(); }
})();