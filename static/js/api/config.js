import { API } from '../constants.js';
import { setStatus, showToast } from '../utils/dom.js';

export async function loadConfig() {
    try {
        const r = await fetch(`${API}/config`);
        if (!r.ok) throw new Error('failed to load config');
        const cfg = await r.json();

        const modelEl = document.getElementById('cfg-model');
        // Sanitize the stored model: `__custom__` is a legacy sentinel that was
        // never a real model name and must never reach Ollama. Fall back to the
        // default and heal the backend so the junk value doesn't persist.
        let currentModel = cfg.model || 'gemma4:e2b';
        if (currentModel === '__custom__' || !currentModel.trim()) {
            currentModel = 'gemma4:e2b';
            try {
                await fetch(`${API}/config`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ model: currentModel }),
                });
            } catch { /* non-fatal — UI still shows the default */ }
        }
        if (modelEl) modelEl.value = currentModel;

        // Sync the ollama model chip label with the loaded value
        const ollamaModelLabel = document.getElementById('ollama-model-label');
        const ollamaOptions = document.querySelectorAll('#ollama-model-options .chip-option');
        if (ollamaModelLabel && ollamaOptions.length) {
            let matched = false;
            ollamaOptions.forEach(opt => {
                if (opt.getAttribute('data-value') === currentModel) {
                    ollamaModelLabel.textContent = opt.textContent.trim();
                    opt.classList.add('active');
                    matched = true;
                } else {
                    opt.classList.remove('active');
                }
            });
            // Persisted custom model (not one of the hardcoded options): add it
            // back to the dropdown as a selectable entry, just before the input row.
            if (!matched) {
                ollamaModelLabel.textContent = currentModel;
                const optionsBox = document.getElementById('ollama-model-options');
                if (optionsBox) {
                    const opt = document.createElement('div');
                    opt.className = 'chip-option active';
                    opt.setAttribute('data-value', currentModel);
                    opt.textContent = currentModel;
                    const customRow = optionsBox.querySelector('.chip-custom-row');
                    optionsBox.insertBefore(opt, customRow);
                }
            }
        }

        setStatus(true, 'connected');

        // Keep the backend's global provider pinned to local. The cloud path
        // is no longer exposed in the UI; the backend routing still exists but
        // every turn runs on Ollama.
        if ((cfg.use_provider || 'ollama') !== 'ollama') {
            try {
                await fetch(`${API}/config`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ use_provider: 'ollama' }),
                });
            } catch { /* non-fatal */ }
        }
    } catch (err) {
        setStatus(false, 'server offline');
    }
}

export async function applyConfig() {
    const updates = {
        model: document.getElementById('cfg-model').value.trim(),
    };

    try {
        // Saved to user_settings.json so a later settings save can't revert it.
        const r = await fetch(`${API}/api/settings`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(updates),
        });
        if (!r.ok) throw new Error('failed to apply config');

        showToast('config applied');
    } catch (err) {
        showToast('failed to apply config');
    }
}


// ── Reindex buttons ───────────────────────────────────────────────────────────

export function bindReindexButtons() {
    const filesBtn = document.getElementById('btn-reindex-files');
    const ocrBtn = document.getElementById('btn-reindex-ocr');

    if (filesBtn) {
        filesBtn.addEventListener('click', async () => {
            if (!confirm('Re-index all workspace files? This runs in the background.')) return;
            try {
                const r = await fetch(`${API}/reindex/files`, { method: 'POST' });
                if (!r.ok) throw new Error();
                showToast('File re-index started');
            } catch {
                showToast('Failed to start file re-index');
            }
        });
    }

    if (ocrBtn) {
        ocrBtn.addEventListener('click', async () => {
            if (!confirm('Re-run OCR on all notes pages? This clears existing OCR output and re-processes everything. May take a few minutes.')) return;
            try {
                const r = await fetch(`${API}/reindex/ocr`, { method: 'POST' });
                if (!r.ok) throw new Error();
                showToast('OCR re-index started');
            } catch {
                showToast('Failed to start OCR re-index');
            }
        });
    }
}
