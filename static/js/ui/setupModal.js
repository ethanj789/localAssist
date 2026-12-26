// Setup dialog: API keys, workspace folder, models, voice-command apps and sites.
import { API } from '../constants.js';
import { showToast } from '../utils/dom.js';
import { loadConfig } from '../api/config.js';
import { setupFolderPicker } from './folderPicker.js';

const KEYS = {
  TAVILY_API_KEY: 'Tavily (web search)',
  GNEWS_API_KEY: 'GNews (news)',
  AZURE_SPEECH_KEY: 'Azure speech key',
  AZURE_SPEECH_REGION: 'Azure speech region',
};

const PLACEHOLDERS = {
  'setup-apps': 'C:\\...\\App.lnk',
  'setup-sites': 'https://...',
  'setup-search': 'https://.../search?q={}',
};

const $ = (id) => document.getElementById(id);

async function api(path, method = 'GET', body) {
  const r = await fetch(`${API}${path}`, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    throw new Error(typeof err.detail === 'string' ? err.detail : `request failed (${r.status})`);
  }
  return r.json();
}

const attempt = async (fn) => {
  try {
    await fn();
  } catch (e) {
    showToast(e.message);
  }
};

function el(tag, props) {
  return Object.assign(document.createElement(tag), props);
}

const button = (text, onClick) =>
  el('button', { type: 'button', className: 'btn btn-reindex', textContent: text, onclick: onClick });

function renderKeys(status) {
  $('setup-keys').replaceChildren(...Object.entries(KEYS).map(([name, label]) => {
    const input = el('input', {
      type: 'password', className: 'mcp-input', autocomplete: 'new-password',
      placeholder: status[name] ? 'set (type to replace)' : 'not set',
    });
    const save = (value) => attempt(async () => {
      renderKeys(await api('/api/secrets', 'POST', { [name]: value }));
      showToast(value ? 'key saved' : 'key cleared');
    });
    const row = el('div', { className: 'setup-row' });
    row.append(input, button('save', () => input.value.trim() && save(input.value)));
    if (status[name]) row.append(button('clear', () => save('')));
    const field = el('div', { className: 'mcp-field' });
    field.append(el('span', { className: 'mcp-field-label', textContent: label }), row);
    return field;
  }));
}

function addRow(listId, name = '', value = '') {
  const row = el('div', { className: 'setup-row' });
  row.append(
    el('input', { className: 'mcp-input setup-name', value: name, placeholder: 'spoken name' }),
    el('input', {
      className: 'mcp-input setup-value', value,
      placeholder: PLACEHOLDERS[listId],
    }),
    button('×', () => row.remove()),
  );
  $(listId).append(row);
}

function renderList(listId, entries) {
  $(listId).replaceChildren();
  Object.entries(entries).forEach(([name, value]) => addRow(listId, name, value));
}

function readList(listId) {
  const out = new Map();
  for (const row of $(listId).children) {
    const name = row.querySelector('.setup-name').value.trim();
    const value = row.querySelector('.setup-value').value.trim();
    if (!name && !value) continue;
    if (!name || !value) throw new Error('fill in both fields or remove the row');
    if (out.has(name)) throw new Error(`"${name}" is listed twice`);
    out.set(name, value);
  }
  return Object.fromEntries(out);
}

// 0 means "use the default" in user_settings.json.
function readNumber(id) {
  const raw = $(id).value.trim();
  const n = Number(raw || 0);
  if (!Number.isFinite(n) || n < 0) throw new Error(`"${raw}" is not a valid number`);
  return n;
}

async function fill() {
  const s = await api('/api/settings');
  $('setup-workspace').value = s.workspace_path;
  $('setup-ollama-url').value = s.ollama.base_url;
  $('setup-model').value = s.model;
  $('setup-num-ctx').value = s.ollama.num_ctx || '';
  $('setup-temperature').value = s.limits.temperature || '';
  $('setup-max-tokens').value = s.limits.max_tokens || '';
  $('setup-stt').value = s.stt_provider;

  const { current } = await api('/api/workspace');
  $('setup-workspace').placeholder = current;
  $('setup-workspace').dataset.start = current;
  renderKeys(await api('/api/secrets'));
  const list = await api('/api/allowlist');
  renderList('setup-apps', list.apps);
  renderList('setup-sites', list.sites);
  renderList('setup-search', list.search);
}

export function initSetupModal() {
  const modal = $('setup-modal');
  if (!modal) return;
  const close = () => modal.classList.remove('active');

  $('btn-setup').addEventListener('click', () => {
    modal.classList.add('active');
    attempt(fill);
  });
  $('close-setup-modal').addEventListener('click', close);
  modal.addEventListener('mousedown', (e) => { if (e.target === modal) close(); });

  setupFolderPicker({
    browseId: 'setup-workspace-browse', pickerId: 'setup-folder-picker', inputId: 'setup-workspace',
  });

  $('setup-save-workspace').addEventListener('click', () => attempt(async () => {
    await api('/api/settings', 'POST', { workspace_path: $('setup-workspace').value.trim() });
    showToast('folder saved; restart the app to apply');
  }));

  $('setup-save-models').addEventListener('click', () => attempt(async () => {
    await api('/api/settings', 'POST', {
      model: $('setup-model').value.trim(),
      stt_provider: $('setup-stt').value,
      ollama: { base_url: $('setup-ollama-url').value.trim(), num_ctx: readNumber('setup-num-ctx') },
      limits: {
        temperature: readNumber('setup-temperature'),
        max_tokens: readNumber('setup-max-tokens'),
      },
    });
    await loadConfig();
    showToast('models saved');
  }));

  $('setup-add-app').addEventListener('click', () => addRow('setup-apps'));
  $('setup-add-site').addEventListener('click', () => addRow('setup-sites'));
  $('setup-add-search').addEventListener('click', () => addRow('setup-search'));
  $('setup-save-allowlist').addEventListener('click', () => attempt(async () => {
    const list = await api('/api/allowlist', 'PUT', {
      apps: readList('setup-apps'), sites: readList('setup-sites'),
      search: readList('setup-search'),
    });
    renderList('setup-apps', list.apps);
    renderList('setup-sites', list.sites);
    renderList('setup-search', list.search);
    showToast('apps and sites saved');
  }));
}
