import { API } from './constants.js';
import { showToast, scrollToBottom, escHtml } from './utils/dom.js';
import { initThemes } from './ui/theme.js';
import { loadConfig, applyConfig, bindReindexButtons, reflectProvider, setProviderLocked, providerLocked } from './api/config.js';
import { bindMcpPanel } from './api/mcp.js';
import { initSettingsPanel } from './api/settings.js';
import {
    sendMessage,
    cancelStream,
    currentConversationId,
    setCurrentConversationId,
    getConversations,
    getConversationDetails,
    renameConversation,
    deleteConversation
} from './api/chat.js';
// import { initVoiceRecorder, bindVoiceButton } from './api/voice.js'; // DEAD CODE — replaced by Web Speech API
// webSpeechVoice.js kept as an accuracy benchmark; the mic button now streams to
// the backend STT service instead.
import { bindSttButton } from './api/sttStream.js';
import { initMemoryUI } from './ui/memory.js';
import { initEditPanel, loadPendingEdit, clearPendingEdit, maybeAutoApprovePending } from './ui/editPanel.js';
import { initCommandPanel, loadPendingCommand, clearPendingCommand } from './ui/commandPanel.js';
import { initSubagentPanel, loadSubagentRuns } from './ui/subagentPanel.js';
import { initDrawers } from './ui/drawer.js';
import { appendMsg, appendMsgAttachments, appendMsgQuotes, appendPill, renderMarkdown, renderMath, appendEditPill, toolRequestLabel, appendToolResultPill, renderCompletionBlock, renderFollowupBlock, renderCommandResultBlock, setThinkingLabel } from './ui/chatRenderer.js';
import { initSkillsAutocomplete, loadSkills, isDropdownVisible } from './ui/skillsAutocomplete.js';
import { initAttachments } from './ui/attachments.js';
import { initQuotes } from './ui/quotes.js';
import { renderDashboard } from './ui/dashboard.js';

async function init() {
    initThemes();
    // initVoiceRecorder();  // DEAD CODE — Whisper-based voice disabled
    // bindVoiceButton();   // DEAD CODE — Whisper-based voice disabled
    bindSttButton();
    bindInputEvents();
    bindButtons();
    initMemoryUI();
    initEditPanel();
    initCommandPanel();
    initSubagentPanel();
    initDrawers(); // shared backdrop + click-outside for the bare .drawer-panel surfaces
    initCustomSelect();
    initAutoScroll();
    initSkillsAutocomplete();
    bindReindexButtons();
    bindMcpPanel();
    bindSettingsAccordion();
    initSettingsPanel();
    initAttachments(showToast);
    initQuotes();

    // Hook up custom events
    document.addEventListener('conversations-updated', loadConversations);
    document.addEventListener('conversation-id-updated', (e) => {
        // A message just created/continued a conversation — pin the provider
        // and the agent mode so neither can be switched mid-chat.
        setProviderLocked(true);
        setModeLocked(true);
        loadConversations();
    });
    document.addEventListener('conversation-title-updated', (e) => {
        const { id, title } = e.detail;
        if (!id || !title) return;
        pendingTitles.set(id, title);
        if (!applyPendingTitle(id)) loadConversations();
    });
    document.addEventListener('conversation-cleared', startNewChat);

    await loadConfig();
    await loadSkills();
    startStatusPolling();

    // Fetch and display existing conversations
    await loadConversations();

    // Start in a fresh, empty chat state instead of resuming the last conversation
    startNewChat(false);
}

function initAutoScroll() {
    const msgs = document.getElementById('messages');
    if (!msgs) return;

    // Scroll writes for a frame are coalesced into one rAF so the per-token
    // innerHTML rebuild can't park the view just short of the true bottom.
    const threshold = 30;
    let stick = true;
    let frame = 0;

    const atBottom = () =>
        msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight <= threshold;

    const pin = () => {
        if (frame) return;
        frame = requestAnimationFrame(() => {
            frame = 0;
            if (!stick) return;
            msgs.scrollTop = msgs.scrollHeight - msgs.clientHeight;
        });
    };

    // Only user input releases the stick, so our own writes can't. Reaching the
    // bottom again re-engages it.
    const release = () => { stick = false; };
    msgs.addEventListener('wheel', e => { if (e.deltaY < 0) release(); }, { passive: true });
    msgs.addEventListener('touchmove', release, { passive: true });
    msgs.addEventListener('pointerdown', e => { if (e.target === msgs) release(); });
    msgs.addEventListener('keydown', e => {
        if (['PageUp', 'ArrowUp', 'Home'].includes(e.key)) release();
    });
    msgs.addEventListener('scroll', () => {
        if (atBottom()) stick = true;
    }, { passive: true });

    const observer = new MutationObserver(pin);
    observer.observe(msgs, { childList: true, subtree: true, characterData: true });

    // Forced scrolls (new turn, conversation load) re-engage the stick, so a
    // user who had scrolled up during the previous turn gets pinned again when
    // they send a new message.
    msgs.addEventListener('stick-to-bottom', () => { stick = true; pin(); });
}

function startStatusPolling() {
    const statusDiv = document.getElementById('embedding-status');
    const evtSource = new EventSource(`${API}/status/stream`);
    let lastBusy = false;

    evtSource.onmessage = (e) => {
        const payload = JSON.parse(e.data);
        if (payload.event === 'status') {
            const isBusy = payload.data === true;
            statusDiv.style.display = isBusy ? 'flex' : 'none';

            if (isBusy && !lastBusy) {
                showToast('Updating embeddings...');
            } else if (!isBusy && lastBusy) {
                showToast('Embeddings updated');
            }
            lastBusy = isBusy;
        }
    };

    evtSource.onerror = () => {
        console.warn('SSE connection lost');
        evtSource.close();
    };
}

function bindInputEvents() {
    const sendBtn = document.getElementById('send-btn');
    const stopBtn = document.getElementById('stop-btn');

    if (sendBtn) {
        sendBtn.addEventListener('click', sendMessage);
    }

    if (stopBtn) {
        stopBtn.addEventListener('click', () => {
            cancelStream();
        });
    }

    // Toggle send/stop button visibility based on streaming state
    const observer = new MutationObserver(() => {
        // sendBtn is disabled during streaming
        const streaming = sendBtn && sendBtn.disabled;
        if (sendBtn) sendBtn.classList.toggle('hidden', streaming);
        if (stopBtn) stopBtn.classList.toggle('hidden', !streaming);
    });

    if (sendBtn) {
        observer.observe(sendBtn, { attributes: true, attributeFilter: ['disabled'] });
    }
}

function bindButtons() {
    const newChatBtn = document.getElementById('new-chat-btn');
    if (newChatBtn) newChatBtn.addEventListener('click', startNewChat);

    // Ollama think toggle — now lives as a sidebar checkbox (#cfg-ollama-thinking)
    // Visibility is managed by config.js syncThinkingRowVisibility()

    const menuToggle = document.querySelector('.menu-toggle');
    const aside = document.querySelector('aside');
    const overlay = document.getElementById('sidebar-overlay');

    if (menuToggle && aside && overlay) {
        menuToggle.addEventListener('click', () => {
            aside.classList.toggle('open');
            overlay.classList.toggle('active');
        });

        overlay.addEventListener('click', closeSidebar);
    }

    const userInput = document.getElementById('user-input');
    if (userInput) {
        userInput.addEventListener('input', function () {
            this.style.height = 'auto';
            this.style.height = Math.min(this.scrollHeight, 140) + 'px';
        });
        userInput.addEventListener('keydown', e => {
            if (e.key === 'Enter' && !e.shiftKey) {
                if (isDropdownVisible()) return; // let the dropdown handle it
                e.preventDefault();
                sendMessage();
            }
        });
    }
}

function initCustomSelect() {
    const wrapper = document.getElementById('model-select-wrapper');
    const trigger = document.getElementById('model-select-trigger');
    const options = wrapper ? wrapper.querySelectorAll('.chip-option') : [];
    const hiddenInput = document.getElementById('model-selector');

    if (!wrapper || !trigger) return;

    trigger.addEventListener('click', (e) => {
        e.stopPropagation();
        wrapper.classList.toggle('open');
    });

    options.forEach(opt => {
        opt.addEventListener('click', () => {
            const val = opt.getAttribute('data-value');
            const icon = opt.querySelector('.chip-opt-icon')?.textContent || '⚡';
            const label = opt.textContent.trim();

            hiddenInput.value = val;
            trigger.innerHTML = `<span class="chip-icon">${icon}</span> ${label}`;

            options.forEach(o => o.classList.remove('active'));
            opt.classList.add('active');

            wrapper.classList.remove('open');
        });
    });

    document.addEventListener('click', () => {
        wrapper.classList.remove('open');
    });

    // ── Ollama model chip-select ──
    const ollamaWrapper = document.getElementById('ollama-model-select-wrapper');
    const ollamaTrigger = document.getElementById('ollama-model-trigger');
    const ollamaOptionsBox = document.getElementById('ollama-model-options');
    const ollamaHidden = document.getElementById('cfg-model');

    if (ollamaWrapper && ollamaTrigger && ollamaOptionsBox) {
        ollamaTrigger.addEventListener('click', (e) => {
            e.stopPropagation();
            ollamaWrapper.classList.toggle('open');
        });

        // Select a model option: update the hidden input, label, active state,
        // and push the change to the backend.
        const selectModel = (val, label) => {
            ollamaHidden.value = val;
            document.getElementById('ollama-model-label').textContent = label;
            ollamaOptionsBox.querySelectorAll('.chip-option').forEach(o => {
                o.classList.toggle('active', o.getAttribute('data-value') === val);
            });
            ollamaWrapper.classList.remove('open');
            applyConfig();
        };

        // Add a model to the dropdown (if not already present) and return its
        // option element. Used for custom models pasted from `ollama list`.
        const ensureOption = (name) => {
            let opt = ollamaOptionsBox.querySelector(
                `.chip-option[data-value="${CSS.escape(name)}"]`
            );
            if (!opt) {
                opt = document.createElement('div');
                opt.className = 'chip-option';
                opt.setAttribute('data-value', name);
                opt.textContent = name;
                // Insert before the custom-input row so it stays last.
                const customRow = ollamaOptionsBox.querySelector('.chip-custom-row');
                ollamaOptionsBox.insertBefore(opt, customRow);
            }
            return opt;
        };

        // Delegated click handler for the preset/custom model options.
        ollamaOptionsBox.addEventListener('click', (e) => {
            const opt = e.target.closest('.chip-option');
            if (!opt) return;
            selectModel(opt.getAttribute('data-value'), opt.textContent.trim());
        });

        // Inline custom-model input: paste a name from `ollama list` and hit
        // Enter to add + select it. Clicks inside the input must not bubble up
        // to the document handler that closes the dropdown.
        const customInput = document.getElementById('ollama-custom-model-input');
        if (customInput) {
            customInput.addEventListener('click', (e) => e.stopPropagation());
            customInput.addEventListener('keydown', (e) => {
                if (e.key !== 'Enter') return;
                e.preventDefault();
                const name = customInput.value.trim();
                if (!name) return;
                ensureOption(name);
                selectModel(name, name);
                customInput.value = '';
            });
        }

        document.addEventListener('click', () => {
            ollamaWrapper.classList.remove('open');
        });
    }

    // Cloud chip toggle
    const cloudChip = document.getElementById('chip-cloud-toggle');
    const cloudLabel = document.getElementById('cloud-chip-label');
    const thinkingChip = document.getElementById('chip-thinking-toggle');
    const ollamaModelChip = document.getElementById('ollama-model-select-wrapper');
    const modeSelector = document.getElementById('model-select-wrapper');

    if (cloudChip) {
        cloudChip.addEventListener('click', () => {
            if (providerLocked) {
                showToast('Provider is locked for this chat — start a new chat to switch');
                return;
            }
            const cfgCloud = document.getElementById('cfg-use-cloud');
            const isNowCloud = !cfgCloud.checked;
            cfgCloud.checked = isNowCloud;
            cloudChip.classList.toggle('active', isNowCloud);
            cloudLabel.textContent = isNowCloud ? 'Cloud' : 'Local';
            // Show/hide thinking chip and ollama model selector (only for local)
            if (thinkingChip) thinkingChip.style.display = isNowCloud ? 'none' : 'inline-flex';
            if (ollamaModelChip) ollamaModelChip.style.display = isNowCloud ? 'none' : '';
            // Show/hide mode selector (only for cloud)
            if (modeSelector) modeSelector.style.display = isNowCloud ? '' : 'none';
            // Auto-apply provider change
            applyConfig();
        });
    }

    if (thinkingChip) {
        thinkingChip.addEventListener('click', () => {
            const cfgThinking = document.getElementById('cfg-ollama-thinking');
            cfgThinking.checked = !cfgThinking.checked;
            thinkingChip.classList.toggle('active', cfgThinking.checked);
        });
    }

    // Agent mode chip: Assistant <-> Coding. Writes #agent-mode (read by
    // sendMessage). Mode is pinned per conversation: the chip is locked (via
    // setModeLocked) once a chat has started, matching the provider lock.
    const modeChip = document.getElementById('chip-mode-toggle');
    if (modeChip) {
        modeChip.addEventListener('click', () => {
            if (modeChip.classList.contains('disabled')) {
                showToast('Mode is locked for this chat — start a new chat to switch');
                return;
            }
            const hidden = document.getElementById('agent-mode');
            const next = (hidden && hidden.value === 'coding') ? 'assistant' : 'coding';
            reflectMode(next);
        });
    }

    setupFolderPicker();

    // Auto-approve chip: frontend-only, per-session, defaults off. Its own
    // `.active` class is the single source of truth — editPanel reads it to
    // decide whether to auto-approve a valid pending edit. Not persisted.
    const autoApproveChip = document.getElementById('chip-auto-approve-toggle');
    if (autoApproveChip) {
        autoApproveChip.addEventListener('click', () => {
            const on = autoApproveChip.classList.toggle('active');
            // If turning on while a valid edit is already pending, apply it now.
            if (on) maybeAutoApprovePending();
        });
    }
}

// ====== AGENT MODE (assistant | coding) ======

/** Reflect a mode in the chip + hidden input without hitting the backend. */
function reflectMode(mode) {
    const m = mode === 'coding' ? 'coding' : 'assistant';
    const hidden = document.getElementById('agent-mode');
    if (hidden) hidden.value = m;
    const chip = document.getElementById('chip-mode-toggle');
    const label = document.getElementById('mode-chip-label');
    if (chip) chip.classList.toggle('active', m === 'coding');
    if (label) label.textContent = m === 'coding' ? 'Coding' : 'Assistant';
    // The coding-root picker only makes sense in coding mode.
    const rootWrap = document.getElementById('coding-root-wrap');
    if (rootWrap) rootWrap.style.display = m === 'coding' ? '' : 'none';
}

/** Lock/unlock the mode chip (locked once a conversation has started). */
function setModeLocked(locked) {
    const chip = document.getElementById('chip-mode-toggle');
    if (!chip) return;
    chip.classList.toggle('disabled', locked);
    chip.setAttribute('aria-disabled', locked ? 'true' : 'false');
    chip.title = locked
        ? 'Mode is locked for this chat — start a new chat to switch'
        : 'Switch agent mode: Assistant (aiWorkspace) or Coding (repo root).';
}

// ====== CODING-ROOT FOLDER PICKER ======
// Drills through server-side directories so the user can pick a coding root by
// clicking instead of typing a full path. Writes the chosen path into
// #coding-root. Backed by GET /coding-dirs.
function setupFolderPicker() {
    const browseBtn = document.getElementById('coding-root-browse');
    const picker = document.getElementById('folder-picker');
    const rootInput = document.getElementById('coding-root');
    if (!browseBtn || !picker || !rootInput) return;

    const pathEl = document.getElementById('folder-picker-path');
    const listEl = document.getElementById('folder-picker-list');
    const useBtn = document.getElementById('folder-picker-use');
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
        browse(rootInput.value.trim());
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

// ====== CONVERSATION MANAGEMENT ======

// Titles streamed over SSE before the sidebar has (re)rendered their row.
// Keyed by conversation id; consumed by loadConversations/applyPendingTitle.
const pendingTitles = new Map();

function applyPendingTitle(id) {
    const title = pendingTitles.get(id);
    if (!title) return false;
    const item = document.querySelector(`.conversation-item[data-id="${id}"]`);
    const titleEl = item && item.querySelector('.conversation-title');
    if (titleEl) {
        titleEl.textContent = title;
        return true;
    }
    return false;
}

async function loadConversations() {
    const listEl = document.getElementById('conversation-list');
    if (!listEl) return;

    try {
        const conversations = await getConversations();
        listEl.innerHTML = '';

        if (conversations.length === 0) {
            listEl.innerHTML = '<div style="color:var(--muted); font-size:12px; padding: 8px 10px; font-style:italic;">No past chats</div>';
            return;
        }

        conversations.forEach(conv => {
            const item = document.createElement('div');
            item.className = 'conversation-item';
            if (conv.id === currentConversationId) {
                item.classList.add('active');
            }
            item.dataset.id = conv.id;

            const textContainer = document.createElement('div');
            textContainer.className = 'conversation-text-container';

            const isCoding = conv.mode === 'coding';
            const badge = document.createElement('span');
            badge.className = 'conversation-mode-badge ' + (isCoding ? 'coding' : 'assistant');
            badge.textContent = isCoding ? '</>' : '»';
            badge.title = isCoding ? 'Coding chat' : 'Assistant chat';
            textContainer.appendChild(badge);

            const titleEl = document.createElement('div');
            titleEl.className = 'conversation-title';
            // A streamed title (pendingTitles) wins over the fetched row: the DB
            // write and this fetch can race, so the freshest title is the one we
            // just received over SSE.
            titleEl.textContent = pendingTitles.get(conv.id) || conv.title || 'Untitled Chat';
            textContainer.appendChild(titleEl);
            item.appendChild(textContainer);

            // Actions
            const actions = document.createElement('div');
            actions.className = 'conversation-actions';

            // Rename Button
            const renameBtn = document.createElement('button');
            renameBtn.className = 'conversation-btn btn-rename';
            renameBtn.title = 'Rename';
            renameBtn.innerHTML = '✏️';
            renameBtn.addEventListener('click', (e) => {
                e.stopPropagation();
                startRename(item, conv.id, titleEl);
            });
            actions.appendChild(renameBtn);

            // Delete Button
            const deleteBtn = document.createElement('button');
            deleteBtn.className = 'conversation-btn btn-delete';
            deleteBtn.title = 'Delete';
            deleteBtn.innerHTML = '🗑️';
            deleteBtn.addEventListener('click', async (e) => {
                e.stopPropagation();
                if (confirm('Delete this conversation?')) {
                    try {
                        await deleteConversation(conv.id);
                        showToast('Conversation deleted');
                    } catch (err) {
                        showToast('Error deleting conversation');
                    }
                }
            });
            actions.appendChild(deleteBtn);

            item.appendChild(actions);

            // Click to resume
            item.addEventListener('click', () => {
                selectConversation(conv.id);
            });

            listEl.appendChild(item);
        });
    } catch (e) {
        console.warn('Failed to load conversations:', e);
    }
}

function startRename(itemEl, id, titleEl) {
    if (itemEl.querySelector('.conversation-title-input')) return;

    const oldTitle = titleEl.textContent;
    titleEl.style.display = 'none';

    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'conversation-title-input';
    input.value = oldTitle;

    const container = titleEl.parentNode;
    container.appendChild(input);
    input.focus();
    input.select();

    async function commitRename() {
        const newTitle = input.value.trim();
        if (newTitle && newTitle !== oldTitle) {
            try {
                await renameConversation(id, newTitle);
                showToast('Renamed conversation');
            } catch (err) {
                showToast('Error renaming conversation');
                titleEl.style.display = 'block';
            }
        } else {
            titleEl.style.display = 'block';
        }
        input.remove();
    }

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            commitRename();
        } else if (e.key === 'Escape') {
            titleEl.style.display = 'block';
            input.remove();
        }
    });

    input.addEventListener('blur', () => {
        setTimeout(commitRename, 200);
    });
}

async function selectConversation(id) {
    if (id === currentConversationId) {
        closeSidebar();
        return;
    }

    closeSidebar();

    try {
        const details = await getConversationDetails(id);
        setCurrentConversationId(id);

        // Pin the UI to whichever provider this conversation was created with,
        // and lock switching. The backend already routes this conversation to
        // its stored provider regardless of the global toggle.
        const convProvider = details.conversation?.provider || 'ollama';
        reflectProvider(convProvider);
        setProviderLocked(true);

        // Pin the UI to the conversation's stored agent mode, locked (the
        // backend ignores a mismatched request mode for an existing chat).
        const convMode = details.conversation?.mode || 'assistant';
        reflectMode(convMode);
        setModeLocked(true);

        // Fill the coding-root input with this chat's stored folder so the user
        // sees where it's pointed. Not locked — they can repoint it mid-chat.
        const rootInput = document.getElementById('coding-root');
        if (rootInput) rootInput.value = details.conversation?.coding_root || '';

        renderConversationHistory(details.messages, id);

        document.querySelectorAll('.conversation-item').forEach(item => {
            if (item.dataset.id === id) {
                item.classList.add('active');
            } else {
                item.classList.remove('active');
            }
        });

        // Restore any durable pending edit for this conversation (survives tab
        // close / reload / server restart). Renders the modal + locks input if
        // one exists, otherwise clears any stale modal.
        loadPendingEdit(id);
        loadPendingCommand(id);

        // Restore this conversation's past subagent runs into the panel (panel
        // stays hidden by default — the user opens it via the button).
        loadSubagentRuns(id);

        showToast('Resumed conversation');
    } catch (err) {
        showToast('Error loading conversation');
        console.error(err);
    }
}

/**
 * Convert a stored file object {type, path:<file_id>, name, pages, hasText, ext}
 * into the attachment descriptor appendMsgAttachments expects, building the
 * per-page /chat-file/ URLs for the rendered pages and a download link to the
 * stored original (raw/<file_id>.<ext>) when we know the extension.
 */
function fileObjectToAttachment(f, conversationId) {
    const fileId = f.path;
    const pages = f.pages || 0;
    // Only ACTUAL images show thumbnail previews. For documents (PDF, etc.) the
    // rendered page PNGs exist on disk but are model-only context — the UI shows
    // just a named chip, not page thumbnails.
    const imageUrls = [];
    if (f.type === 'image') {
        for (let i = 1; i <= pages; i++) {
            imageUrls.push(`/chat-file/${conversationId}/${fileId}/${i}.png`);
        }
    }
    // Link the chip to the real stored original rather than a base64 data URL.
    const originalUrl = f.ext
        ? `/chat-file/${conversationId}/raw/${fileId}.${f.ext}`
        : null;
    return {
        type: f.type,
        name: f.name,
        pages,
        imageUrls,
        originalUrl,
    };
}

function renderConversationHistory(messages, conversationId) {
    const msgs = document.getElementById('messages');
    msgs.innerHTML = '';

    let lastAssistantDiv = null;
    // Map each tool_call_id → its tool name, so a later `tool` result row can be
    // labeled with the tool that produced it (results are stored in separate
    // rows linked only by tool_call_id).
    const toolNameByCallId = new Map();
    // tool_call_id → command string, so a run_command result row renders as a
    // command-result block labeled with the command that produced it.
    const commandByCallId = new Map();

    messages.forEach(msg => {
        if (msg.role === 'user') {
            const userDiv = appendMsg('user', escHtml(msg.content));
            // Restore attached files from their stored file objects. Page images
            // are served from disk via /chat-file/<conv>/<file_id>/<n>.png; the
            // model is NOT re-fed from this render (the agent rehydrates
            // server-side). Non-image files also get a chip linking to the
            // original. The extracted text already lives in msg.content.
            if (msg.files && msg.files.length) {
                // The files channel holds two kinds: real file objects
                // (pdf/image → thumbnails/chips) and `type:"quote"` entries
                // (highlighted page text → a quote card). Split and render each.
                const quotes = msg.files.filter(f => f && f.type === 'quote');
                const realFiles = msg.files.filter(f => !f || f.type !== 'quote');
                if (quotes.length) appendMsgQuotes(userDiv, quotes);
                if (realFiles.length) {
                    const items = realFiles.map(f => fileObjectToAttachment(f, conversationId));
                    appendMsgAttachments(userDiv, items);
                }
            }
            lastAssistantDiv = null;
        } else if (msg.role === 'assistant') {
            const div = appendMsg('assistant', '');
            lastAssistantDiv = div;
            const body = div.querySelector('.msg-body');
            const flow = div.querySelector('.msg-flow');

            // Render thinking block if present — into the flow container
            if (msg.thinking_content) {
                const details = document.createElement('details');
                details.className = 'thinking-block';

                const summary = document.createElement('summary');
                summary.className = 'thinking-summary';
                setThinkingLabel(summary, 'thoughts');
                details.appendChild(summary);

                const content = document.createElement('div');
                content.className = 'thinking-content md-content';
                renderMarkdown(content, msg.thinking_content);
                renderMath(content);
                details.appendChild(content);

                flow.appendChild(details);
            }

            // Rationale: a coding-mode assistant message can carry BOTH content
            // (the one-line rationale written before the call) AND tool_calls.
            // Render that rationale into the flow BEFORE the tool pills so the
            // order matches the live stream (rationale → action). A plain final
            // answer (content, no tool_calls) is handled by the body mdDiv below.
            if (msg.content && msg.tool_calls && msg.tool_calls.length > 0) {
                const rat = document.createElement('div');
                rat.className = 'md-content coding-text-block';
                flow.appendChild(rat);
                renderMarkdown(rat, msg.content);
                renderMath(rat);
            }

            // Render tool calls as pills in the flow container. Edits get the
            // SAME rich expandable pill (action/path/anchor/content) they had
            // during the live stream — the args are persisted in the stored
            // tool_calls JSON, so reopening a chat keeps full context instead of
            // collapsing to a bare "tool requested: propose_edit".
            if (msg.tool_calls && msg.tool_calls.length > 0) {
                msg.tool_calls.forEach(tc => {
                    const fn = tc.function || tc;
                    const name = fn.name;
                    let args = {};
                    try {
                        args = typeof fn.arguments === 'string' ? JSON.parse(fn.arguments) : (fn.arguments || {});
                    } catch (e) {
                        args = {};
                    }
                    const callId = tc.id || tc.tool_call_id;
                    if (callId) toolNameByCallId.set(callId, name);
                    if (name === 'propose_edit') {
                        appendEditPill(div, {
                            tool: name,
                            path: args.path || '',
                            action: args.action || 'replace',
                            anchor: args.anchor || '',
                            content: args.content || '',
                            summary: args.summary || '',
                        });
                    } else if (name === 'attempt_completion') {
                        // Coding terminator: same completion block as the live
                        // stream, not a generic tool pill.
                        renderCompletionBlock(div, args.summary || 'Task complete.');
                    } else if (name === 'ask_followup') {
                        renderFollowupBlock(div, args.question || '');
                    } else if (name === 'run_command') {
                        // Show the proposed command as a pill; its result row
                        // (below) renders as a command-result block.
                        if (callId) commandByCallId.set(callId, args.command || '');
                        appendPill(div, `$ ${args.command || ''}`, 'done');
                    } else {
                        appendPill(div, toolRequestLabel(name, args), 'done');
                    }
                });
            }

            // Plain final answer (content with NO tool_calls). A tool-call turn's
            // content is the rationale, already rendered into the flow above.
            if (msg.content && !(msg.tool_calls && msg.tool_calls.length > 0)) {
                const mdDiv = document.createElement('div');
                mdDiv.className = 'md-content';
                body.appendChild(mdDiv);
                renderMarkdown(mdDiv, msg.content);
                renderMath(mdDiv);
            }
        } else if (msg.role === 'tool') {
            // Render the stored tool result under the assistant turn that made
            // the call. Edit outcomes (Applied / rejected / NOT applied) get a
            // distinct state pill; other tool results collapse to an expandable
            // "got result" pill. Pair to the call by tool_call_id when we can,
            // falling back to the current assistant turn.
            const host = lastAssistantDiv;
            if (host && msg.content) {
                const name = toolNameByCallId.get(msg.tool_call_id) || 'tool';
                // The coding terminators already rendered their own block from
                // the assistant tool_calls row above; their stored tool-result
                // rows are internal bookkeeping, so don't double-render them.
                if (name === 'attempt_completion' || name === 'ask_followup') {
                    // skip — block already rendered from the tool_calls row
                } else if (name === 'run_command') {
                    // Render the command output as a command-result block,
                    // matching the live stream.
                    renderCommandResultBlock(host, commandByCallId.get(msg.tool_call_id) || '', msg.content);
                } else {
                    appendToolResultPill(host, name, msg.content);
                }
            }
        }
    });

    scrollToBottom(msgs, true);
    pinToBottomAfterLayout(msgs);
}

function pinToBottomAfterLayout(container) {
    if (!container) return;
    requestAnimationFrame(() => scrollToBottom(container, true));
    setTimeout(() => scrollToBottom(container, true), 120);
    setTimeout(() => scrollToBottom(container, true), 400);

    container.querySelectorAll('img').forEach(img => {
        if (!img.complete) {
            img.addEventListener('load', () => scrollToBottom(container, true), { once: true });
        }
    });
}

// Collapse the slide-in sidebar (mobile / narrow side-panel layout). No-op on
// desktop where the sidebar is always docked and these classes aren't used.
function closeSidebar() {
    const aside = document.querySelector('aside');
    const overlay = document.getElementById('sidebar-overlay');
    if (aside) aside.classList.remove('open');
    if (overlay) overlay.classList.remove('active');
}

function startNewChat(showNotification = true) {
    closeSidebar();
    setCurrentConversationId(null);
    const messagesEl = document.getElementById('messages');
    if (messagesEl) {
        messagesEl.innerHTML = '';
        // Empty chat → show the home dashboard (clock + weather + news). It's
        // pure chrome and gets wiped the moment a message is sent or another
        // conversation is opened (both clear #messages).
        renderDashboard(messagesEl);
    }

    // A fresh chat has no pending edit — hide any stale modal and unlock input.
    clearPendingEdit();

    // Fresh chat → clear any subagent runs from the previous conversation.
    loadSubagentRuns(null);

    const userInput = document.getElementById('user-input');
    if (userInput) {
        userInput.value = '';
        userInput.style.height = 'auto';
    }

    document.querySelectorAll('.conversation-item').forEach(item => {
        item.classList.remove('active');
    });

    // Fresh chat: unlock provider switching and reset to Local default.
    setProviderLocked(false);
    reflectProvider('ollama');

    // Fresh chat: unlock mode switching and reset to Assistant.
    setModeLocked(false);
    reflectMode('assistant');
    const rootInput = document.getElementById('coding-root');
    if (rootInput) rootInput.value = '';

    // Only show the toast when this is a deliberate "New Chat" action, not the
    // click Event (the button handler passes the event as the first arg) and
    // not the initial startup call that passes false.
    if (showNotification === true) {
        showToast('Started new conversation');
    }
}

// ====== SETTINGS ACCORDION ======

function bindAccordion(toggleId, contentId, arrowId) {
    const toggleBtn = document.getElementById(toggleId);
    const content = document.getElementById(contentId);
    const arrow = document.getElementById(arrowId);
    if (!toggleBtn || !content) return;

    toggleBtn.addEventListener('click', () => {
        const isHidden = content.style.display === 'none';
        content.style.display = isHidden ? 'flex' : 'none';
        toggleBtn.classList.toggle('open', isHidden);
        if (arrow) arrow.textContent = isHidden ? '▾' : '▸';
    });
}

function bindSettingsAccordion() {
    bindAccordion('mcp-toggle-btn', 'mcp-content', 'mcp-arrow');
    bindAccordion('settings-toggle-btn', 'settings-content', 'settings-arrow');
}

// Start application
init();
