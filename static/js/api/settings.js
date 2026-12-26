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
  const leanPrompt = document.getElementById('cfg-lean-prompt');
  const leanTools = document.getElementById('cfg-lean-tools');
  if (!enabled && !micIcon && !leanPrompt && !leanTools) return;
  const numbers = {
    volume_steps: document.getElementById('cfg-dictation-volume-steps'),
    press_delay_ms: document.getElementById('cfg-dictation-press-delay'),
  };

  try {
    const s = await fetchSettings();
    const d = (s && s.dictation) || {};
    const l = (s && s.lean) || {};
    if (enabled) setOn(enabled, !!d.enabled);
    if (micIcon) setOn(micIcon, !!d.show_mic_icon);
    if (leanPrompt) setOn(leanPrompt, !!l.prompt);
    if (leanTools) setOn(leanTools, !!l.tools);
    for (const [key, input] of Object.entries(numbers)) input.value = d[key];
  } catch {
    // Leave defaults (off) if the read fails; toggling still works.
  }

  // `section` is the settings subtree the key lives under (dictation / lean);
  // the optimistic flip reverts on a failed save.
  const onToggle = (section, key, el) => async () => {
    const next = !isOn(el);
    setOn(el, next);
    try {
      await patchSettings({ [section]: { [key]: next } });
    } catch {
      setOn(el, !next);
      showToast('could not save setting');
    }
  };

  for (const [key, input] of Object.entries(numbers)) {
    input.addEventListener('change', async () => {
      if (input.value === '' || !input.checkValidity()) {
        showToast(`enter a whole number from ${input.min} to ${input.max}`);
        return;
      }
      try {
        await patchSettings({ dictation: { [key]: Number(input.value) } });
      } catch {
        showToast('could not save setting');
      }
    });
  }

  if (enabled) enabled.addEventListener('click', onToggle('dictation', 'enabled', enabled));
  if (micIcon) micIcon.addEventListener('click', onToggle('dictation', 'show_mic_icon', micIcon));
  if (leanPrompt) leanPrompt.addEventListener('click', onToggle('lean', 'prompt', leanPrompt));
  if (leanTools) leanTools.addEventListener('click', onToggle('lean', 'tools', leanTools));
}
