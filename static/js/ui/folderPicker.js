// Folder picker backed by GET /coding-dirs; writes the chosen path into an input.
import { API } from '../constants.js';
import { showToast } from '../utils/dom.js';

export function setupFolderPicker({ browseId, pickerId, inputId }) {
    const browseBtn = document.getElementById(browseId);
    const picker = document.getElementById(pickerId);
    const rootInput = document.getElementById(inputId);
    if (!browseBtn || !picker || !rootInput) return;

    const pathEl = picker.querySelector('.folder-picker-path');
    const listEl = picker.querySelector('.folder-picker-list');
    const useBtn = picker.querySelector('.folder-picker-btn');
    let current = '';

    async function browse(path) {
        try {
            const url = `${API}/coding-dirs` + (path ? `?path=${encodeURIComponent(path)}` : '');
            const res = await fetch(url);
            if (!res.ok) throw new Error('bad status');
            const data = await res.json();
            current = data.current;
            render(data);
        } catch (e) {
            showToast('Could not list folders');
        }
    }

    function render(data) {
        pathEl.textContent = data.current;
        listEl.innerHTML = '';
        if (data.parent) {
            listEl.appendChild(folderRow('⬆', '..', () => browse(data.parent)));
        }
        if (!data.dirs.length) {
            const empty = document.createElement('div');
            empty.className = 'folder-picker-empty';
            empty.textContent = 'No subfolders';
            listEl.appendChild(empty);
        }
        data.dirs.forEach(name => {
            const child = data.current.replace(/[\\/]+$/, '') +
                (data.current.includes('\\') ? '\\' : '/') + name;
            listEl.appendChild(folderRow('📁', name, () => browse(child)));
        });
    }

    function folderRow(icon, name, onClick) {
        const row = document.createElement('button');
        row.type = 'button';
        row.className = 'folder-picker-row';
        const ic = document.createElement('span');
        ic.className = 'folder-picker-row-icon';
        ic.textContent = icon;
        const label = document.createElement('span');
        label.className = 'folder-picker-row-name';
        label.textContent = name;
        row.append(ic, label);
        row.title = name;
        row.addEventListener('click', onClick);
        return row;
    }

    function open() {
        picker.hidden = false;
        browse(rootInput.value.trim() || rootInput.dataset.start || '');
    }
    function close() { picker.hidden = true; }

    browseBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (picker.hidden) open(); else close();
    });
    useBtn.addEventListener('click', () => {
        rootInput.value = current;
        close();
    });
    // Close on outside click.
    document.addEventListener('click', (e) => {
        if (!picker.hidden && !picker.contains(e.target) && e.target !== browseBtn) close();
    });
}
