import { THEMES, FONTS, NEW_THEMES } from '../constants.js';
import { lsSet, lsGet } from '../utils/storage.js';

const root = document.documentElement;
const LEGACY_VARS = Object.keys(THEMES.default);

let legacyOptionsHtml = '';

export function applyTheme(id) {
    const vars = THEMES[id] ?? THEMES.default;
    Object.entries(vars).forEach(([k, v]) => {
        if (k !== '--sans') root.style.setProperty(k, v);
    });
    lsSet('theme', id);
    // Re-apply the current font so it wins over anything the theme might've set
    applyFont(lsGet('font') ?? 'dm');
}

export function applyFont(id) {
    root.style.setProperty('--sans', FONTS[id] ?? FONTS.dm);
    lsSet('font', id);
}

function applyNewTheme(id) {
    const theme = NEW_THEMES[id] ? id : 'dark';
    root.dataset.theme = theme;
    localStorage.setItem('themeNew', theme);
}

function moveStatusNodes(toBar) {
    const bar = document.getElementById('statusbar');
    const side = document.querySelector('aside');
    const status = document.getElementById('status-dot')?.closest('.status-dot');
    const embed = document.getElementById('embedding-status');
    if (!bar || !side || !status || !embed) return;
    (toBar ? bar : side).append(status, embed);
}

function fillThemeSelect(select, ui) {
    if (ui === 'new') {
        select.innerHTML = Object.entries(NEW_THEMES)
            .map(([id, label]) => `<option value="${id}">${label}</option>`).join('');
        select.value = root.dataset.theme;
    } else {
        select.innerHTML = legacyOptionsHtml;
        select.value = lsGet('theme') ?? 'default';
    }
}

export function applyUi(ui) {
    const next = ui === 'legacy' ? 'legacy' : 'new';
    root.dataset.ui = next;
    localStorage.setItem('ui', next);

    const themeSelect = document.getElementById('theme-select');
    const uiSelect = document.getElementById('ui-select');
    if (uiSelect) uiSelect.value = next;

    if (next === 'new') {
        [...LEGACY_VARS, '--sans'].forEach(k => root.style.removeProperty(k));
        applyNewTheme(localStorage.getItem('themeNew') || 'dark');
    } else {
        applyTheme(lsGet('theme') ?? 'default');
    }
    moveStatusNodes(next === 'new');
    if (themeSelect) fillThemeSelect(themeSelect, next);
}

export function initThemes() {
    const themeSelect = document.getElementById('theme-select');
    const uiSelect = document.getElementById('ui-select');
    if (themeSelect) legacyOptionsHtml = themeSelect.innerHTML;

    if (uiSelect) uiSelect.addEventListener('change', e => applyUi(e.target.value));
    if (themeSelect) {
        themeSelect.addEventListener('change', e => {
            if (root.dataset.ui === 'new') applyNewTheme(e.target.value);
            else applyTheme(e.target.value);
        });
    }

    const fontSelect = document.getElementById('font-select');
    if (fontSelect) {
        fontSelect.addEventListener('change', e => applyFont(e.target.value));
        fontSelect.value = lsGet('font') ?? 'dm';
    }

    applyUi(localStorage.getItem('ui') || 'new');
}
