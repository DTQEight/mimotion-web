const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

let state = { settings: {}, accounts: [], status: {}, runs: [] };
let prevRunning = false;
let activeTab = 'overview';
let authed = false;

function esc(text) {
  return String(text ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

let toastTimer = null;
function toast(message, isError = false) {
  const el = $('#toast');
  el.textContent = message;
  el.classList.toggle('error', isError);
  el.classList.remove('hidden');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add('hidden'), isError ? 6000 : 3000);
}

async function api(path, options = {}) {
  const opts = { ...options, credentials: 'same-origin', headers: {} };
  if (opts.body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(path, opts);
  if (res.status === 401) {
    authed = false;
    showLogin();
    throw new Error('未登录');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `请求失败 (${res.status})`);
  return data;
}

function showLogin() {
  $('#login').classList.remove('hidden');
  $('#login-password').focus();
}

function hideLogin() {
  $('#login').classList.add('hidden');
  $('#login-password').value = '';
  $('#login-error').textContent = '';
}

/* ---------------- 登录 ---------------- */
$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const password = $('#login-password').value;
  if (!password) return;
  try {
    const res = await fetch('/api/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      $('#login-error').textContent = data.detail || '密码错误';
      return;
    }
    hideLogin();
    authed = true;
    await loadState(true);
  } catch (err) {
    $('#login-error').textContent = '网络异常，请重试';
  }
});

$('#btn-logout').addEventListener('click', async () => {
  try {
    await fetch('/api/logout', { method: 'POST' });
  } catch (_) {}
  authed = false;
  showLogin();
});

/* ---------------- Tab ---------------- */
function switchTab(name) {
  activeTab = name;
  $$('.tab').forEach((t) => t.classList.toggle('active', t.dataset.tab === name));
  $$('.panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${name}`));
  if (name === 'logs') loadRuns();
  if (name === 'trend') showTrend();
}

$('#tabs').addEventListener('click', (e) => {
  const tab = e.target.closest('.tab');
  if (tab) switchTab(tab.dataset.tab);
});

document.addEventListener('click', (e) => {
  const goto = e.target.closest('[data-goto]');
  if (goto) switchTab(goto.dataset.goto);
});

/* ---------------- 状态加载 ---------------- */
async function loadState(applyForms = false) {
  const data = await api('/api/state');
  state = data;
  if (applyForms) {
    applySettingsToForm();
    applyHours();
  }
  renderStats();
  renderAccounts();
  renderStatus(data.status);
  renderRecentRuns();
  renderNextRun(data.next_run, data.settings);
  if (activeTab === 'logs') loadRuns();
}

function applySettingsToForm() {
  const s = state.settings;
  $('#min-step').value = s.min_step;
  $('#max-step').value = s.max_step;
  $('#scale-by-time').checked = !!s.scale_by_time;
  $('#increment-only').checked = !!s.increment_only;
  $('#retry').value = s.retry;
  $('#sleep-gap').value = s.sleep_gap;
  $('#concurrent').checked = !!s.concurrent;

  $('#schedule-enabled').checked = !!s.schedule_enabled;
  $('#random-minute').checked = !!s.random_minute;
  $('#minute').value = s.minute;
  $('#minute-field').style.display = s.random_minute ? 'none' : '';

  $('#push-mode').value = s.push_mode;
  $('#pushplus-max').value = s.pushplus_max;
  $('#pushplus-token').value = s.pushplus_token || '';
  $('#pushplus-hour').value = s.pushplus_hour || '';
  $('#wecom-key').value = s.wecom_key || '';
  $('#telegram-token').value = s.telegram_token || '';
  $('#telegram-chat').value = s.telegram_chat_id || '';
  $('#web-password').value = '';
}

function applyHours() {
  const hours = state.settings.hours || [];
  $$('#hours-chips .chip').forEach((chip) => {
    chip.classList.toggle('active', hours.includes(Number(chip.dataset.hour)));
  });
}

function renderNextRun(nextRun, settings) {
  const enabled = !!(settings && settings.schedule_enabled);
  const text = enabled ? (nextRun || '未安排') : '定时已关闭';
  const short = nextRun ? nextRun.slice(5, 16) : '-';
  $('#stat-next').textContent = enabled && nextRun ? short : '已关闭';
  $('#stat-next-sub').textContent = enabled ? '按计划自动执行' : '可在“定时”中开启';
  $('#top-next').textContent = `下次执行：${text}`;
  $('#next-run-note').textContent = `下次执行：${text}`;
}

function renderStats() {
  const accounts = state.accounts || [];
  const enabled = accounts.filter((a) => a.enabled);
  $('#stat-accounts').textContent = enabled.length;
  $('#stat-accounts-sub').textContent = `共 ${accounts.length} 个`;

  const reports = accounts.filter((a) => a.last_run_at).sort((a, b) => (a.last_run_at < b.last_run_at ? 1 : -1));
  const latest = reports[0];
  const lastStat = $('#stat-last');
  lastStat.classList.remove('success', 'error');
  if (state.runs && state.runs.length) {
    const run = state.runs[0];
    lastStat.textContent = run.status === 'success' ? '成功' : run.status === 'skipped' ? '跳过' : '失败';
    lastStat.classList.add(run.status === 'success' ? 'success' : 'error');
    $('#stat-last-time').textContent = run.started_at || '';
  } else {
    lastStat.textContent = '-';
    $('#stat-last-time').textContent = '';
  }
  if (latest) {
    $('#stat-step').textContent = latest.last_step ?? '-';
    $('#stat-step-user').textContent = `${latest.username} · ${latest.last_run_at}`;
  } else {
    $('#stat-step').textContent = '-';
    $('#stat-step-user').textContent = '';
  }
}

function customInfoText(account) {
  const parts = [];
  const hours = String(account.custom_hours || '').trim();
  if (hours) {
    const list = hours
      .split(',')
      .map((h) => h.trim())
      .filter(Boolean)
      .map((h) => h.padStart(2, '0'));
    if (list.length) parts.push(`自定义 ${list.join(',')}`);
  }
  const lo = Number(account.custom_min_step) || 0;
  const hi = Number(account.custom_max_step) || 0;
  if (lo || hi) parts.push(`${lo || '-'}~${hi || '-'}`);
  return parts.join(' · ');
}

function renderAccounts() {
  const tbody = $('#accounts-body');
  const accounts = state.accounts || [];
  $('#accounts-empty').classList.toggle('hidden', accounts.length > 0);
  tbody.innerHTML = accounts
    .map((a) => {
      let badge = '<span class="badge">未执行</span>';
      if (a.last_status === 'success') badge = '<span class="badge success">成功</span>';
      if (a.last_status === 'failed') badge = `<span class="badge error" title="${esc(a.last_message)}">失败</span>`;
      const custom = customInfoText(a);
      return `
      <tr>
        <td>
          <div class="user">${esc(a.username)}</div>
          ${custom ? `<div class="sub">${esc(custom)}</div>` : ''}
        </td>
        <td class="sub">${esc(a.remark || '-')}</td>
        <td>
          <label class="switch">
            <input type="checkbox" data-action="toggle" data-id="${a.id}" ${a.enabled ? 'checked' : ''}>
            <span></span>
          </label>
        </td>
        <td>${badge}</td>
        <td>${a.last_step ?? '-'}</td>
        <td class="sub">${esc(a.last_run_at || '-')}</td>
        <td class="right">
          <button class="link-btn" data-action="test" data-id="${a.id}">测试</button>
          <button class="link-btn" data-action="edit" data-id="${a.id}">编辑</button>
          <button class="link-btn danger" data-action="delete" data-id="${a.id}">删除</button>
        </td>
      </tr>`;
    })
    .join('');
}

function renderStatus(status) {
  if (!status) return;
  const running = !!status.running;
  $('#btn-run').disabled = running;
  const pill = $('#pill-status');
  pill.classList.toggle('running', running);
  pill.querySelector('span').textContent = running ? '执行中' : '空闲';

  const total = status.total || 0;
  const done = status.done || 0;
  if (running) {
    $('#run-progress').classList.remove('hidden');
    $('#run-progress-bar').style.width = total ? `${Math.round((done / total) * 100)}%` : '8%';
    $('#run-meta').textContent = `${status.trigger === 'schedule' ? '定时触发' : '手动触发'} · 开始于 ${status.started_at} · ${done}/${total}`;
  } else {
    $('#run-progress').classList.add('hidden');
    $('#run-meta').textContent = status.finished_at
      ? `${status.summary || '已结束'} · 完成于 ${status.finished_at}`
      : '空闲';
  }

  const logEl = $('#run-log');
  const lines = status.log || [];
  logEl.textContent = lines.length ? lines.join('\n') : running ? '执行中…' : '等待执行…';
  logEl.scrollTop = logEl.scrollHeight;

  if (prevRunning && !running) {
    trendData = null;
    loadState(false).catch(() => {});
  }
  prevRunning = running;
}

function renderRecentRuns() {
  const runs = state.runs || [];
  const box = $('#recent-runs');
  if (!runs.length) {
    box.innerHTML = '<p class="muted">暂无记录</p>';
    return;
  }
  box.innerHTML = runs
    .map(
      (r) => `
    <div class="run-item" data-open-run="${r.id}">
      <div class="left">
        ${statusBadge(r.status)}
        <span class="summary">${esc(r.summary || '执行中…')}</span>
      </div>
      <span class="time">${esc(r.started_at)}</span>
    </div>`
    )
    .join('');
}

function statusBadge(status) {
  if (status === 'success') return '<span class="badge success">成功</span>';
  if (status === 'failed') return '<span class="badge error">失败</span>';
  if (status === 'skipped') return '<span class="badge warn">跳过</span>';
  return '<span class="badge">运行中</span>';
}

/* ---------------- 立即执行 ---------------- */
$('#btn-run').addEventListener('click', async () => {
  try {
    await api('/api/run', { method: 'POST' });
    toast('任务已开始');
    setTimeout(pollStatus, 400);
  } catch (err) {
    toast(err.message, true);
  }
});

/* ---------------- 账号 ---------------- */
$('#accounts-body').addEventListener('click', async (e) => {
  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  const id = Number(btn.dataset.id);
  const account = state.accounts.find((a) => a.id === id);
  if (!account) return;

  if (btn.dataset.action === 'edit') {
    openAccountModal(account);
  } else if (btn.dataset.action === 'delete') {
    if (!confirm(`确定删除账号 ${account.username} 吗？`)) return;
    try {
      await api(`/api/accounts/${id}`, { method: 'DELETE' });
      toast('已删除');
      await loadState(false);
    } catch (err) {
      toast(err.message, true);
    }
  } else if (btn.dataset.action === 'test') {
    btn.disabled = true;
    toast('正在校验账号…');
    try {
      const res = await api(`/api/accounts/${id}/test`, { method: 'POST' });
      toast(res.message, !res.ok);
      await loadState(false);
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  }
});

$('#accounts-body').addEventListener('change', async (e) => {
  const input = e.target.closest('[data-action="toggle"]');
  if (!input) return;
  try {
    await api(`/api/accounts/${Number(input.dataset.id)}`, {
      method: 'PUT',
      body: { enabled: input.checked },
    });
    toast(input.checked ? '已启用' : '已停用');
    await loadState(false);
  } catch (err) {
    toast(err.message, true);
    input.checked = !input.checked;
  }
});

function openAccountModal(account = null) {
  $('#account-form').reset();
  $('#acc-id').value = account ? account.id : '';
  $('#acc-username').value = account ? account.username : '';
  $('#acc-remark').value = account ? account.remark || '' : '';
  $('#acc-hours').value = account ? account.custom_hours || '' : '';
  $('#acc-min-step').value = account && Number(account.custom_min_step) ? Number(account.custom_min_step) : '';
  $('#acc-max-step').value = account && Number(account.custom_max_step) ? Number(account.custom_max_step) : '';
  $('#acc-enabled').checked = account ? !!account.enabled : true;
  $('#acc-password').value = '';
  $('#acc-password').required = !account;
  $('#modal-title').textContent = account ? '编辑账号' : '新增账号';
  $('#acc-password-hint').textContent = account ? '留空表示不修改密码' : 'Zepp Life 登录密码';
  $('#account-modal').classList.remove('hidden');
  $('#acc-username').focus();
}

$('#btn-add-account').addEventListener('click', () => openAccountModal());
$('#btn-cancel-account').addEventListener('click', () => $('#account-modal').classList.add('hidden'));
$('#account-modal').addEventListener('click', (e) => {
  if (e.target.id === 'account-modal') e.target.classList.add('hidden');
});

$('#account-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const id = $('#acc-id').value;
  const username = $('#acc-username').value.trim();
  const password = $('#acc-password').value;
  const remark = $('#acc-remark').value.trim();
  const enabled = $('#acc-enabled').checked;
  const customHours = $('#acc-hours').value.trim();
  const customMinStep = Number($('#acc-min-step').value) || 0;
  const customMaxStep = Number($('#acc-max-step').value) || 0;
  if (!username) return toast('请填写账号', true);
  if (!id && !password) return toast('请填写密码', true);
  if (customMinStep && customMaxStep && customMinStep > customMaxStep) {
    return toast('自定义最小步数不能大于最大步数', true);
  }
  try {
    if (id) {
      await api(`/api/accounts/${id}`, {
        method: 'PUT',
        body: {
          username,
          password: password || null,
          remark,
          enabled,
          custom_hours: customHours,
          custom_min_step: customMinStep,
          custom_max_step: customMaxStep,
        },
      });
      toast('账号已更新');
    } else {
      await api('/api/accounts', {
        method: 'POST',
        body: {
          username,
          password,
          remark,
          enabled,
          custom_hours: customHours,
          custom_min_step: customMinStep,
          custom_max_step: customMaxStep,
        },
      });
      toast('账号已添加');
    }
    $('#account-modal').classList.add('hidden');
    await loadState(false);
  } catch (err) {
    toast(err.message, true);
  }
});

$('#btn-clear-tokens').addEventListener('click', async () => {
  if (!confirm('清除所有账号的登录缓存？下次执行会重新登录。')) return;
  try {
    await api('/api/tokens/clear', { method: 'POST' });
    toast('登录缓存已清除');
  } catch (err) {
    toast(err.message, true);
  }
});

/* ---------------- 定时 ---------------- */
function buildHourChips() {
  const box = $('#hours-chips');
  box.innerHTML = Array.from({ length: 24 }, (_, h) => `<button type="button" class="chip" data-hour="${h}">${String(h).padStart(2, '0')}:00</button>`).join('');
}
buildHourChips();

$('#hours-chips').addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (chip) chip.classList.toggle('active');
});

$('#random-minute').addEventListener('change', (e) => {
  $('#minute-field').style.display = e.target.checked ? 'none' : '';
});

$('#btn-save-schedule').addEventListener('click', async () => {
  const hours = $$('#hours-chips .chip.active').map((c) => Number(c.dataset.hour));
  const body = {
    schedule_enabled: $('#schedule-enabled').checked,
    random_minute: $('#random-minute').checked,
    minute: Number($('#minute').value) || 0,
    hours,
  };
  if (body.schedule_enabled && !hours.length) return toast('请至少选择一个执行小时', true);
  try {
    const res = await api('/api/settings', { method: 'PUT', body });
    toast('定时设置已保存');
    state.settings = res.settings;
    state.next_run = res.next_run;
    applySettingsToForm();
    applyHours();
    renderNextRun(res.next_run, res.settings);
  } catch (err) {
    toast(err.message, true);
  }
});

/* ---------------- 推送 ---------------- */
$('#btn-save-push').addEventListener('click', async () => {
  const body = {
    push_mode: $('#push-mode').value,
    pushplus_max: Number($('#pushplus-max').value) || 30,
    pushplus_token: $('#pushplus-token').value.trim(),
    pushplus_hour: $('#pushplus-hour').value.trim(),
    wecom_key: $('#wecom-key').value.trim(),
    telegram_token: $('#telegram-token').value.trim(),
    telegram_chat_id: $('#telegram-chat').value.trim(),
  };
  try {
    const res = await api('/api/settings', { method: 'PUT', body });
    state.settings = res.settings;
    toast('推送设置已保存');
  } catch (err) {
    toast(err.message, true);
  }
});

$('#btn-test-push').addEventListener('click', async () => {
  const btn = $('#btn-test-push');
  btn.disabled = true;
  try {
    const res = await api('/api/push/test', { method: 'POST' });
    toast(res.message || '测试消息已发送');
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

/* ---------------- 执行设置 ---------------- */
$('#btn-save-settings').addEventListener('click', async () => {
  const body = {
    min_step: Number($('#min-step').value),
    max_step: Number($('#max-step').value),
    scale_by_time: $('#scale-by-time').checked,
    increment_only: $('#increment-only').checked,
    retry: Number($('#retry').value),
    sleep_gap: Number($('#sleep-gap').value),
    concurrent: $('#concurrent').checked,
  };
  if (body.min_step > body.max_step) return toast('最小步数不能大于最大步数', true);
  try {
    const res = await api('/api/settings', { method: 'PUT', body });
    state.settings = res.settings;
    applySettingsToForm();
    toast('执行设置已保存');
  } catch (err) {
    toast(err.message, true);
  }
});

$('#btn-save-password').addEventListener('click', async () => {
  const password = $('#web-password').value.trim();
  if (password.length < 4) return toast('访问密码至少 4 位', true);
  try {
    await api('/api/settings', { method: 'PUT', body: { web_password: password } });
    $('#web-password').value = '';
    toast('访问密码已修改');
  } catch (err) {
    toast(err.message, true);
  }
});

$('#btn-clear-runs').addEventListener('click', async () => {
  if (!confirm('清空所有运行记录？')) return;
  try {
    await api('/api/runs', { method: 'DELETE' });
    toast('运行记录已清空');
    await loadState(false);
    if (activeTab === 'logs') loadRuns();
  } catch (err) {
    toast(err.message, true);
  }
});

/* ---------------- 日志 ---------------- */
async function loadRuns() {
  try {
    const res = await api('/api/runs?limit=50');
    const box = $('#runs-list');
    if (!res.runs.length) {
      box.innerHTML = '<p class="muted">暂无运行记录</p>';
      return;
    }
    box.innerHTML = res.runs
      .map(
        (r) => `
      <div class="run-item" data-open-run="${r.id}">
        <div class="left">
          ${statusBadge(r.status)}
          <span class="summary">${esc(r.summary || '执行中…')}</span>
        </div>
        <span class="time">${esc(r.started_at)}</span>
      </div>`
      )
      .join('');
  } catch (err) {
    toast(err.message, true);
  }
}

document.addEventListener('click', async (e) => {
  const item = e.target.closest('[data-open-run]');
  if (!item) return;
  const id = item.dataset.openRun;
  try {
    const run = await api(`/api/runs/${id}`);
    if (activeTab !== 'logs') switchTab('logs');
    $('#log-title').textContent = `#${run.id} · ${run.trigger === 'schedule' ? '定时' : '手动'} · ${run.started_at}`;
    $('#run-detail').textContent = run.log || '（无日志）';
    $('#run-detail').scrollTop = 0;
  } catch (err) {
    toast(err.message, true);
  }
});

$('#btn-refresh-runs').addEventListener('click', loadRuns);

/* ---------------- 趋势 ---------------- */
const TREND_COLORS = ['#2dd4bf', '#60a5fa', '#fbbf24', '#f472b6', '#a78bfa', '#34d399', '#fb923c', '#38bdf8'];
const TREND_W = 760;
const TREND_H = 300;
const TREND_PAD = { l: 58, r: 20, t: 20, b: 36 };
let trendData = null;
let trendLayout = null;
let trendScope = 'day';
let trendDayLabel = '';
const trendHidden = new Set();

function maskName(name) {
  const text = String(name ?? '');
  if (text.length > 8) return `${text.slice(0, 3)}****${text.slice(-4)}`;
  return text;
}

function fmtStep(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return '-';
  if (num >= 10000) return `${(num / 10000).toFixed(1)}万`;
  return num.toLocaleString('zh-CN');
}

function smoothPath(points) {
  if (!points.length) return '';
  if (points.length === 1) return `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 0; i < points.length - 1; i += 1) {
    const p0 = points[i - 1] || points[i];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[i + 2] || p2;
    const k = 0.16;
    const c1x = p1.x + (p2.x - p0.x) * k;
    const c1y = p1.y + (p2.y - p0.y) * k;
    const c2x = p2.x - (p3.x - p1.x) * k;
    const c2y = p2.y - (p3.y - p1.y) * k;
    d += ` C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  }
  return d;
}

async function loadTrend() {
  try {
    if (trendScope === 'today') {
      const data = await api('/api/stats/today');
      trendDayLabel = data.day || '';
      const raw = data.series || [];
      let longest = null;
      raw.forEach((s) => {
        if (!longest || (s.points || []).length > (longest.points || []).length) longest = s;
      });
      const times = ((longest && longest.points) || []).map((p) => p.time);
      trendData = {
        days: times,
        series: raw.map((s) => ({
          account_id: s.account_id,
          username: s.username,
          values: times.map((_, i) => {
            const point = (s.points || [])[i];
            return point ? point.step : null;
          }),
        })),
      };
    } else {
      trendDayLabel = '';
      trendData = await api(`/api/stats?days=${Number($('#trend-days').value) || 14}`);
    }
    renderTrend();
  } catch (err) {
    toast(err.message, true);
  }
}

async function showTrend() {
  if (trendScope === 'today') {
    await loadTrend();
    return;
  }
  const days = Number($('#trend-days').value) || 14;
  if (trendData && (trendData.days || []).length === days) {
    renderTrend();
    return;
  }
  await loadTrend();
}

function hideTrendTooltip() {
  const tip = $('#trend-tooltip');
  if (tip) tip.classList.add('hidden');
  const guide = $('#trend-guide');
  if (guide) guide.classList.add('hidden');
  $$('#trend-chart [data-hit-idx]').forEach((el) => el.classList.add('hidden'));
}

function renderTrend() {
  const svg = $('#trend-chart');
  const legend = $('#trend-legend');
  const emptyTip = $('#trend-empty');
  if (!trendData || !svg) return;
  hideTrendTooltip();

  const days = trendData.days || [];
  const daysCount = days.length;
  const plotW = TREND_W - TREND_PAD.l - TREND_PAD.r;
  const plotH = TREND_H - TREND_PAD.t - TREND_PAD.b;
  const stepX = daysCount > 1 ? plotW / (daysCount - 1) : 0;
  const baseY = TREND_PAD.t + plotH;

  const series = (trendData.series || []).map((item, i) => {
    const values = item.values || [];
    const lastVal = [...values].reverse().find((v) => v !== null && v !== undefined);
    return {
      id: Number(item.account_id),
      name: maskName(item.username),
      color: TREND_COLORS[i % TREND_COLORS.length],
      values,
      lastVal,
    };
  });

  legend.innerHTML = series
    .map(
      (s) => `<button type="button" class="trend-legend-item${trendHidden.has(s.id) ? ' off' : ''}" data-trend-id="${s.id}">
        <i style="background:${s.color}"></i><span>${esc(s.name)}</span><b>${fmtStep(s.lastVal)}</b></button>`
    )
    .join('');

  const visible = series.filter((s) => !trendHidden.has(s.id));
  let maxVal = 0;
  visible.forEach((s) => {
    s.values.forEach((v) => {
      const num = Number(v);
      if (v !== null && v !== undefined && Number.isFinite(num) && num > maxVal) maxVal = num;
    });
  });
  const hasData = maxVal > 0;
  const isHiddenAll = series.length > 0 && visible.length === 0;

  if (svg.parentElement) svg.parentElement.classList.toggle('hidden', !hasData);
  emptyTip.classList.toggle('hidden', hasData);
  if (!hasData) {
    svg.innerHTML = '';
    trendLayout = null;
    emptyTip.textContent = isHiddenAll
      ? '所有账号已隐藏，点击图例可重新显示。'
      : trendScope === 'today'
        ? '今天还没有执行记录，执行一次后即可查看。'
        : '暂无数据，成功执行后即可查看趋势。';
    return;
  }
  emptyTip.textContent = '暂无数据，成功执行后即可查看趋势。';

  const yMax = Math.max(2000, Math.ceil((maxVal * 1.12) / 1000) * 1000);
  const labelOf = (v) => (trendScope === 'today' ? String(v) : String(v).slice(5));
  const yFor = (v) => TREND_PAD.t + plotH - (Number(v) / yMax) * plotH;
  const xFor = (i) => TREND_PAD.l + i * stepX;

  let defs = '';
  visible.forEach((s) => {
    defs += `<linearGradient id="tg-${s.id}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="${s.color}" stop-opacity="0.26"></stop>
      <stop offset="100%" stop-color="${s.color}" stop-opacity="0"></stop>
    </linearGradient>`;
  });

  let out = `<defs>${defs}</defs>`;
  for (let i = 0; i <= 4; i += 1) {
    const y = TREND_PAD.t + (plotH * i) / 4;
    out += `<line class="chart-grid" x1="${TREND_PAD.l}" y1="${y.toFixed(1)}" x2="${TREND_W - TREND_PAD.r}" y2="${y.toFixed(1)}"></line>`;
    out += `<text class="chart-axis" x="${TREND_PAD.l - 10}" y="${(y + 4).toFixed(1)}" text-anchor="end">${fmtStep(Math.round(yMax * (1 - i / 4)))}</text>`;
  }

  const labelStep = Math.max(1, Math.ceil(daysCount / 6));
  const labelIdx = [];
  for (let i = 0; i < daysCount; i += labelStep) labelIdx.push(i);
  const lastIdx = daysCount - 1;
  if (labelIdx[labelIdx.length - 1] !== lastIdx) {
    if (lastIdx - labelIdx[labelIdx.length - 1] < Math.ceil(labelStep * 0.6)) labelIdx.pop();
    labelIdx.push(lastIdx);
  }
  labelIdx.forEach((i) => {
    out += `<text class="chart-axis" x="${xFor(i).toFixed(1)}" y="${TREND_H - 10}" text-anchor="middle">${esc(labelOf(days[i]))}</text>`;
  });

  visible.forEach((s) => {
    const points = [];
    s.values.forEach((v, i) => {
      if (v === null || v === undefined) return;
      const num = Number(v);
      if (!Number.isFinite(num)) return;
      points.push({ x: xFor(i), y: yFor(num), i });
    });

    const segments = [];
    let seg = [];
    points.forEach((p) => {
      if (seg.length && p.i !== seg[seg.length - 1].i + 1) {
        segments.push(seg);
        seg = [];
      }
      seg.push(p);
    });
    if (seg.length) segments.push(seg);

    segments.forEach((segPoints) => {
      if (segPoints.length < 2) return;
      const line = smoothPath(segPoints);
      const area = `${line} L ${segPoints[segPoints.length - 1].x.toFixed(1)} ${baseY.toFixed(1)} L ${segPoints[0].x.toFixed(1)} ${baseY.toFixed(1)} Z`;
      out += `<path d="${area}" fill="url(#tg-${s.id})" stroke="none"></path>`;
      out += `<path class="trend-line" pathLength="1" d="${line}" stroke="${s.color}"></path>`;
    });

    points.forEach((p) => {
      out += `<circle class="trend-point" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="2.6" fill="${s.color}"></circle>`;
      out += `<circle class="trend-hit hidden" data-hit-idx="${p.i}" cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="5" fill="${s.color}" stroke="#e6edf7" stroke-width="1.5"></circle>`;
    });
  });

  out += `<line id="trend-guide" class="trend-guide hidden" x1="0" y1="${TREND_PAD.t}" x2="0" y2="${baseY}"></line>`;
  out += `<rect id="trend-overlay" x="${TREND_PAD.l}" y="${TREND_PAD.t}" width="${plotW}" height="${plotH}" fill="transparent"></rect>`;
  svg.innerHTML = out;

  trendLayout = { xs: days.map((_, i) => xFor(i)), days, series: visible };
}

function onTrendMove(e) {
  if (!trendLayout) return;
  const svg = $('#trend-chart');
  const wrap = svg.closest('.chart-wrap');
  const rect = svg.getBoundingClientRect();
  const scaleX = TREND_W / rect.width;
  const px = (e.clientX - rect.left) * scaleX;
  const xs = trendLayout.xs;
  if (!xs.length || px < xs[0] - 14 || px > xs[xs.length - 1] + 14) {
    hideTrendTooltip();
    return;
  }

  let idx = 0;
  let best = Infinity;
  xs.forEach((x, i) => {
    const dist = Math.abs(x - px);
    if (dist < best) {
      best = dist;
      idx = i;
    }
  });

  const guide = $('#trend-guide');
  if (guide) {
    guide.setAttribute('x1', xs[idx].toFixed(1));
    guide.setAttribute('x2', xs[idx].toFixed(1));
    guide.classList.remove('hidden');
  }
  svg.querySelectorAll('[data-hit-idx]').forEach((el) => {
    el.classList.toggle('hidden', Number(el.dataset.hitIdx) !== idx);
  });

  const rows = trendLayout.series
    .filter((s) => s.values[idx] !== null && s.values[idx] !== undefined)
    .map(
      (s) => `<div class="tt-row"><i style="background:${s.color}"></i><span>${esc(s.name)}</span><b>${Number(
        s.values[idx]
      ).toLocaleString('zh-CN')}</b></div>`
    )
    .join('');

  const tip = $('#trend-tooltip');
  const shownDay =
    trendScope === 'today' ? `${trendDayLabel} ${trendLayout.days[idx]}` : trendLayout.days[idx];
  tip.innerHTML = `<div class="tt-date">${esc(shownDay)}</div>${
    rows || '<div class="tt-empty">当天无记录</div>'
  }`;
  tip.classList.remove('hidden');

  const wrapRect = wrap.getBoundingClientRect();
  const tipW = tip.offsetWidth;
  const tipH = tip.offsetHeight;
  let left = e.clientX - wrapRect.left + 16;
  let top = e.clientY - wrapRect.top + 14;
  if (left + tipW > wrapRect.width - 8) left = Math.max(8, wrapRect.width - tipW - 8);
  if (top + tipH > wrapRect.height - 8) top = Math.max(8, wrapRect.height - tipH - 8);
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}

$('#trend-chart').addEventListener('mousemove', onTrendMove);
$('#trend-chart').addEventListener('mouseleave', hideTrendTooltip);

$('#trend-scope').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-scope]');
  if (!btn || btn.dataset.scope === trendScope) return;
  trendScope = btn.dataset.scope;
  $$('#trend-scope .seg-btn').forEach((item) =>
    item.classList.toggle('on', item.dataset.scope === trendScope)
  );
  $('#trend-days').classList.toggle('hidden', trendScope === 'today');
  $('#trend-subtitle').textContent =
    trendScope === 'today' ? '今天每次执行成功写入的步数' : '每天最后一次成功写入的步数';
  trendHidden.clear();
  trendData = null;
  loadTrend();
});

$('#trend-legend').addEventListener('click', (e) => {
  const btn = e.target.closest('[data-trend-id]');
  if (!btn) return;
  const id = Number(btn.dataset.trendId);
  if (trendHidden.has(id)) trendHidden.delete(id);
  else trendHidden.add(id);
  renderTrend();
});

$('#trend-days').addEventListener('change', () => {
  trendHidden.clear();
  trendData = null;
  loadTrend();
});

$('#btn-refresh-trend').addEventListener('click', () => {
  trendData = null;
  loadTrend();
});


/* ---------------- 轮询 ---------------- */
async function pollStatus() {
  if (!authed) return;
  try {
    const res = await api('/api/status?tail=300');
    state.status = res.status;
    state.next_run = res.next_run;
    renderStatus(res.status);
    renderNextRun(res.next_run, state.settings);
  } catch (_) {
    /* 未登录时由 api 处理 */
  }
}
setInterval(pollStatus, 2500);

/* ---------------- 初始化 ---------------- */
(async function init() {
  try {
    const res = await fetch('/api/session', { credentials: 'same-origin' });
    const data = await res.json();
    if (!data.authed) {
      showLogin();
      return;
    }
    hideLogin();
    authed = true;
    await loadState(true);
  } catch (_) {
    showLogin();
  }
})();
