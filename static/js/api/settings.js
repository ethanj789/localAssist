// General user settings (GET/POST /api/settings). Currently drives the two
// dictation toggles; other UI settings migrate here over time.

import { API } from '../constants.js';
import { showToast } from '../utils/dom.js';

async function fetchSettings() {
  const r = await fetch(`${API}/api/settings`);
  if (!r.ok) throw new Error(`GET /api/settings ${r.status}`);
  return r.json();
}

async function patchSettings(patch) {
  const r = await fetch(`${API}/api/settings`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
  if (!r.ok) throw new Error(`POST /api/settings ${r.status}`);
  return r.json();
}

const isOn = (el) => el.getAttribute('aria-checked') === 'true';
const setOn = (el, on) => el.setAttribute('aria-checked', on ? 'true' : 'false');

export async function initSettingsPanel() {
  const enabled = document.getElementById('cfg-dictation-enabled');
  const micIcon = document.getElementById('cfg-dictation-mic-icon');
  if (!enabled && !micIcon) return;

  try {
    const s = await fetchSettings();
    const d = (s && s.dictation) || {};
    if (enabled) setOn(enabled, !!d.enabled);
    if (micIcon) setOn(micIcon, !!d.show_mic_icon);
  } catch {
    // Leave defaults (off) if the read fails; toggling still works.
  }

  const onToggle = (key, el) => async () => {
    const next = !isOn(el);
    setOn(el, next);
    try {
      await patchSettings({ dictation: { [key]: next } });
    } catch {
      setOn(el, !next); // revert the optimistic flip
      showToast('could not save setting');
    }
  };

  if (enabled) enabled.addEventListener('click', onToggle('enabled', enabled));
  if (micIcon) micIcon.addEventListener('click', onToggle('show_mic_icon', micIcon));
}
