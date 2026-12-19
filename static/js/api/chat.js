import { API } from '../constants.js';
import { escHtml, setStatus, showToast, scrollToBottom } from '../utils/dom.js';
import { appendMsg, appendMsgAttachments, appendMsgQuotes, appendPill, renderLinkCard, renderMarkdown, renderActionButton, createThinkingBlock, setThinkingLabel, renderMarkdownStreaming, flushStreamingMarkdown, cancelStreamingMarkdown, appendOllamaStats, renderMath, upgradeFileChipLinks, upgradeImageThumbLinks, appendEditPill, appendEditRejectPill, toolRequestLabel, appendToolResultPill, renderCompletionBlock, renderFollowupBlock, renderCommandResultBlock } from '../ui/chatRenderer.js';
import { handleConfirmRequired, hasPendingEdit } from '../ui/editPanel.js';
import { handleCommandConfirm } from '../ui/commandPanel.js';
import { handleSubagentEvent, resetSubagentBatch } from '../ui/subagentPanel.js';
import { getPendingAttachments, hasPendingAttachments, clearPendingAttachments } from '../ui/attachments.js';
import { getPendingQuote, hasPendingQuote, clearPendingQuote } from '../ui/quotes.js';
import { hasPendingCommand } from '../ui/commandPanel.js';

export let isStreaming = false;
export let currentConversationId = null;
let currentAbortController = null;

export function setIsStreaming(value) {
    isStreaming = value;
}

export function setCurrentConversationId(value) {
    currentConversationId = value;
}

export function cancelStream() {
    if (currentAbortController) {
        currentAbortController.abort();
        currentAbortController = null;
    }
}

export async function getConversations() {
    const res = await fetch(`${API}/conversations`);
    if (!res.ok) throw new Error('Failed to fetch conversations');
    return await res.json();
}

export async function getConversationDetails(id) {
    const res = await fetch(`${API}/conversations/${id}`);
    if (!res.ok) throw new Error('Failed to fetch conversation details');
    return await res.json();
}

export async function renameConversation(id, title) {
    const res = await fetch(`${API}/conversations/${id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title }),
    });
    if (!res.ok) throw new Error('Failed to rename conversation');
    document.dispatchEvent(new CustomEvent('conversations-updated'));
    return await res.json();
}

export async function deleteConversation(id) {
    const res = await fetch(`${API}/conversations/${id}`, {
        method: 'DELETE',
    });
    if (!res.ok) throw new Error('Failed to delete conversation');
    if (currentConversationId === id) {
        currentConversationId = null;
        document.dispatchEvent(new CustomEvent('conversation-cleared'));
    }
    document.dispatchEvent(new CustomEvent('conversations-updated'));
    return await res.json();
}


export async function sendMessage(customText = null) {
    if (isStreaming) return;

    // Backstop: a pending edit must be resolved before a new message. The input
    // is also disabled in this state, so this normally never fires — it mirrors
    // the backend's 409 guard on /chat.
    if (hasPendingEdit()) {
        showToast('Resolve the pending edit before sending a new message.');
        return;
    }
    if (hasPendingCommand()) {
        showToast('Approve or reject the pending command before sending a new message.');
        return;
    }

    let text = '';
    if (customText && typeof customText === 'string') {
        text = customText.trim();
    } else {
        const input = document.getElementById('user-input');
        if (!input) return;
        text = input.value.trim();
        input.value = '';
        input.style.height = 'auto';
    }

    // Capture any staged attachments, then clear the composer strip so a
    // follow-up message doesn't re-send them. Each is a {name, dataUrl} object.
    const attachments = hasPendingAttachments() ? getPendingAttachments() : [];

    // A highlighted-page quote rides the SAME attachments channel as a
    // `type:"quote"` object (text only — not a file). The server routes it
    // around prep_file and folds it into model-only context. Captured and
    // cleared alongside attachments so a follow-up message doesn't re-send it.
    const quote = hasPendingQuote() ? getPendingQuote() : null;
    const outgoing = quote ? [...attachments, quote] : attachments;

    if (!text && outgoing.length === 0) return;
    clearPendingAttachments();
    clearPendingQuote();

    setIsStreaming(true);
    document.getElementById('send-btn').disabled = true;
    setStatus(true, 'thinking...');

    // New turn: re-arm the subagent panel's auto-slide-out so the first
    // subagent of THIS turn opens the panel (the user may have hidden it).
    resetSubagentBatch();

    const userDiv = appendMsg('user', escHtml(text));
    if (attachments.length) appendMsgAttachments(userDiv, attachments);
    if (quote) appendMsgQuotes(userDiv, [quote]);
    scrollToBottom(document.getElementById('messages'), true);

    // Build the assistant bubble + streaming state. userDiv is passed so the
    // files_prepared event can upgrade this turn's optimistic file chips.
    const { state, cursor } = createAssistantStream({ userDiv });

    const modelSelector = document.getElementById('model-selector');
    const model = modelSelector ? modelSelector.value : 'default';

    const thinkEl = document.getElementById('cfg-ollama-thinking');
    const ollamaThinking = thinkEl ? thinkEl.checked : false;

    const modeEl = document.getElementById('agent-mode');
    const agentMode = modeEl ? modeEl.value : 'assistant';

    const rootEl = document.getElementById('coding-root');
    const codingRoot = (agentMode === 'coding' && rootEl) ? rootEl.value.trim() : '';

    currentAbortController = new AbortController();
    const signal = currentAbortController.signal;

    try {
        const resp = await fetch(`${API}/chat`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                message: text,
                model: model,
                conversation_id: currentConversationId,
                ollama_thinking: ollamaThinking,
                attachments: outgoing,
                mode: agentMode,
                coding_root: codingRoot,
                provider: document.getElementById('cfg-use-cloud')?.checked ? 'openrouter' : 'ollama',
            }),
            signal,
        });

        await consumeChatStream(resp, state);
    } catch (e) {
        handleStreamError(e, state);
    } finally {
        currentAbortController = null;
        cursor.remove();
        setIsStreaming(false);
        document.getElementById('send-btn').disabled = false;
        setStatus(true, 'ready');
    }
}

/**
 * Create a fresh assistant message bubble (with a blinking cursor and an empty
 * markdown container) plus the per-turn streaming `state` object that
 * handleStreamEvent mutates. Reused by both the /chat send path and the
 * /respond resume path so a resumed turn renders identically to a live one.
 *
 * @param {object} opts
 * @param {HTMLElement} [opts.userDiv] the user message bubble for this turn, if any
 * @returns {{state: object, aDiv: HTMLElement, cursor: HTMLElement}}
 */
export function createAssistantStream({ userDiv = null } = {}) {
    const aId = 'msg-' + Date.now();
    const aDiv = appendMsg('assistant', '', aId);
    scrollToBottom(document.getElementById('messages'), true);

    const aBody = aDiv.querySelector('.msg-body');
    const mdDiv = document.createElement('div');
    mdDiv.className = 'md-content';
    const cursor = document.createElement('span');
    cursor.className = 'cursor';
    aBody.appendChild(mdDiv);
    aBody.appendChild(cursor);

    const state = {
        aDiv,
        userDiv,
        mdDiv,
        fullText: '',
        currentPill: null,
        cursor,
        linkCards: [],
        actionButtons: [],
        thinkingBlock: null,
        ollamaStats: null,
    };

    return { state, aDiv, cursor };
}

/**
 * Drive an assistant message from an SSE Response body. Reads the stream,
 * splits on SSE record boundaries, parses each `data:` line and dispatches it
 * to handleStreamEvent against the supplied `state`. Shared by /chat and
 * /respond so the resumed turn uses the exact same rendering path.
 */
export async function consumeChatStream(resp, state) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });

        const lines = buf.split('\n\n');
        buf = lines.pop();

        for (const line of lines) {
            if (!line.startsWith('data: ')) continue;
            let parsed;
            try { parsed = JSON.parse(line.slice(6)); } catch { continue; }

            const { event, data } = parsed;
            handleStreamEvent(event, data, state);
        }
    }
}

/**
 * Shared error handling for an interrupted/failed assistant stream. Renders the
 * stop indicator on user abort, or an inline error otherwise.
 */
/**
 * Resolve a pending edit (approve/reject) and resume the agent turn. POSTs to
 * /respond and consumes the returned SSE stream — the resumed turn — through
 * the exact same assistant-bubble + handleStreamEvent path used by /chat. This
 * is the key behavioral change: approval is no longer fire-and-forget, it
 * reopens the chat stream.
 *
 * @param {string} conversationId
 * @param {string} toolCallId
 * @param {('approve'|'reject')} decision
 * @returns {Promise<boolean>} true if the stream was started, false on a
 *   pre-stream error (e.g. 409 no-matching-pending) so the caller can keep the
 *   modal open.
 */
export async function respondToPendingEdit(conversationId, toolCallId, decision, reason = null) {
    if (isStreaming) return false;

    setIsStreaming(true);
    const sendBtn = document.getElementById('send-btn');
    if (sendBtn) sendBtn.disabled = true;
    setStatus(true, 'thinking...');

    // Resumed turn can spawn subagents too — re-arm the auto-slide-out.
    resetSubagentBatch();

    const { state, cursor } = createAssistantStream({});

    currentAbortController = new AbortController();
    const signal = currentAbortController.signal;

    try {
        const resp = await fetch(`${API}/respond`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                conversation_id: conversationId,
                toolCallId: toolCallId,
                decision: decision,
                reason: reason,
            }),
            signal,
        });

        if (!resp.ok) {
            // Contract: 409 when toolCallId doesn't match the current pending
            // edit. Surface the detail and leave the modal to the caller. Remove
            // the empty assistant bubble we optimistically created.
            let detail = `error ${resp.status}`;
            try { detail = (await resp.json()).detail || detail; } catch (_) { /* no body */ }
            state.aDiv.remove();
            showToast(detail);
            setStatus(true, 'ready');
            return false;
        }

        await consumeChatStream(resp, state);
        return true;
    } catch (e) {
        handleStreamError(e, state);
        return true;
    } finally {
        currentAbortController = null;
        cursor.remove();
        setIsStreaming(false);
        if (sendBtn) sendBtn.disabled = false;
        setStatus(true, 'ready');
    }
}

export function handleStreamError(e, state) {
    const aBody = state.aDiv.querySelector('.msg-body');
    if (e.name === 'AbortError') {
        // User cancelled — show a subtle indicator
        const meta = document.createElement('div');
        meta.className = 'meta';
        meta.textContent = '⏹ stopped';
        aBody.appendChild(meta);
        setStatus(true, 'stopped');
    } else {
        aBody.innerHTML = `<span style="color:var(--warn)">error: ${e.message}</span>`;
        setStatus(false, 'error');
    }
}

/**
 * Close the currently-open thinking block (if any) and mark thinking as
 * interrupted so the NEXT thinking_token starts a fresh block. In sequential
 * (coding) mode it ALSO closes the current plain-text block so the next content
 * run starts a fresh block below. Keeps the transcript a real chronological
 * sequence (text → thinking → tool → text → completion …) instead of merging
 * consecutive turns into one top-anchored block. Shared by every "an action
 * happened" event (tool/edit/command/completion/thinking).
 */
function interruptThinking(state) {
    if (state.thinkingBlock && state.thinkingBlock.open) {
        state.thinkingBlock.open = false;
        const summary = state.thinkingBlock.querySelector('.thinking-summary');
        if (summary) setThinkingLabel(summary, 'thoughts');
    }
    if (state.thinkingBlock) state._thinkingInterrupted = true;
    // Sequential mode: end the current text run so the next token starts a new
    // block appended at the current tail of the flow.
    if (state.sequential) state._textInterrupted = true;
}

/**
 * Sequential (coding) mode: return the active plain-text block, creating a
 * fresh `.md-content` appended to the message flow when none is active or the
 * previous one was interrupted by an action. Each content run becomes its own
 * block, rendered in arrival order alongside pills/thinking.
 */
function currentTextBlock(state, aDiv) {
    if (!state._textBlock || state._textInterrupted) {
        const flow = aDiv.querySelector('.msg-flow');
        const block = document.createElement('div');
        block.className = 'md-content coding-text-block';
        block._raw = '';
        flow.appendChild(block);
        state._textBlock = block;
        state._textInterrupted = false;
    }
    return state._textBlock;
}

export function handleStreamEvent(event, data, state) {
    const { aDiv, mdDiv } = state;

    if (event === 'coding_mode') {
        // Coding turn: switch plain-text rendering to sequential blocks (see
        // currentTextBlock). Hide the single top-anchored assistant mdDiv so it
        // doesn't sit empty above the sequence.
        state.sequential = true;
        if (mdDiv) mdDiv.style.display = 'none';
    }

    if (event === 'conversation_id') {
        setCurrentConversationId(data);
        document.dispatchEvent(new CustomEvent('conversation-id-updated', { detail: data }));
    }

    if (event === 'title') {
        try {
            const payload = typeof data === 'string' ? JSON.parse(data) : data;
            document.dispatchEvent(new CustomEvent('conversation-title-updated', {
                detail: { id: payload.conversation_id, title: payload.title },
            }));
        } catch (_) { /* malformed title payload — the done refresh still catches it */ }
    }

    if (event === 'files_prepared') {
        // The server persisted this turn's attachments. Upgrade the optimistic
        // (link-less) file chips into real links to the stored originals so they
        // open in a new tab immediately, without waiting for a reload.
        try {
            const payload = typeof data === 'string' ? JSON.parse(data) : data;
            if (state.userDiv && payload && payload.conversation_id) {
                upgradeFileChipLinks(state.userDiv, payload.conversation_id, payload.files || []);
                upgradeImageThumbLinks(state.userDiv, payload.conversation_id, payload.files || []);
            }
        } catch (_) { /* non-fatal: chip still links after reload */ }
    }

    if (event === 'token') {
        // Collapse any open thinking block once content starts (both modes).
        if (!state._thinkingCollapsed) {
            state._thinkingCollapsed = true;
            const flow = aDiv.querySelector('.msg-flow');
            flow.querySelectorAll('.thinking-block').forEach(block => {
                block.open = false;
                const summary = block.querySelector('.thinking-summary');
                if (summary) setThinkingLabel(summary, 'thoughts');
            });
        }
        if (state.sequential) {
            // Coding: append to the current sequential text block (a new one if
            // an action just interrupted), rendered in arrival order.
            const block = currentTextBlock(state, aDiv);
            block._raw += data;
            renderMarkdownStreaming(block, block._raw);
        } else {
            state.fullText += data;
            renderMarkdownStreaming(mdDiv, state.fullText);
        }
    }

    if (event === 'clear_tokens') {
        // The model emitted some content tokens then decided to call a tool instead.
        // Wipe the streamed text so we don't show stray pre-tool content.
        if (state.sequential) {
            // Drop the in-progress sequential text block entirely.
            if (state._textBlock) {
                state._textBlock.remove();
                state._textBlock = null;
            }
            state._textInterrupted = true;
        } else {
            state.fullText = '';
            cancelStreamingMarkdown(mdDiv);
            mdDiv.innerHTML = '';
        }
        // Reset so thinking blocks collapse properly when real content arrives later
        state._thinkingCollapsed = false;
    }

    if (event === 'thinking_token') {
        const flow = aDiv.querySelector('.msg-flow');
        // Thinking after a text run ends that run (sequential mode) so the next
        // content block appears below the thinking, in order.
        if (state.sequential) state._textInterrupted = true;
        // If there's no active thinking block (first time, or after a tool call),
        // create a new one so thinking and tool pills interleave chronologically.
        if (!state.thinkingBlock || state._thinkingInterrupted) {
            state.thinkingBlock = createThinkingBlock(flow);
            state.thinkingBlock.open = true;
            state._thinkingInterrupted = false;
        }
        const contentEl = state.thinkingBlock.contentEl;
        contentEl._raw = (contentEl._raw || '') + data;
        renderMarkdownStreaming(contentEl, contentEl._raw, () => { contentEl.scrollTop = contentEl.scrollHeight; });
    }

    if (event === 'ollama_stats') {
        state.ollamaStats = JSON.parse(data);
    }



    if (event === 'tool_requested') {
        const info = JSON.parse(data);
        const label = toolRequestLabel(info.tool, info.args || {});
        interruptThinking(state);  // close thinking + end text run (sequential)
        appendPill(aDiv, label, 'done');
    }

    if (event === 'searching') {
        const info = JSON.parse(data);
        const label = info.label || (info.tool === 'web_search'
            ? `searching: "${info.args?.query}" (${info.count}/${info.max})`
            : `fetching: ${info.args?.url?.slice(0, 40)}...`);
        interruptThinking(state);
        state.currentPill = appendPill(aDiv, label, 'active');
    }

    if (event === 'search_result') {
        if (state.currentPill) {
            state.currentPill.className = 'search-pill done';
            state.currentPill.innerHTML = `✓ ${state.currentPill.textContent.trim()}`;
        }
    }

    if (event === 'tool_result') {
        // Render the tool's result as a pill live, matching what the reload path
        // draws from the stored role:"tool" rows (so the transcript looks the
        // same whether you stay in the chat or reopen it). Edits are handled by
        // their own edit_proposed/edit_rejected/confirm_required flow and never
        // emit tool_result, so this only covers generic tool results.
        try {
            const info = typeof data === 'string' ? JSON.parse(data) : data;
            appendToolResultPill(aDiv, info.tool, info.result);
        } catch (_) { /* non-fatal: result still shows after reload */ }
    }

    if (event === 'status') {
        interruptThinking(state);
        appendPill(aDiv, data, 'done', { collapsed: true });
    }

    if (event === 'model') {
        const info = JSON.parse(data);
        appendPill(aDiv, `model: ${info.provider}/${info.model}`, 'done', { collapsed: true });
    }

    if (event === 'link_card') {
        state.linkCards.push(JSON.parse(data));
    }

    if (event === 'action_button') {
        console.log(data)
        state.actionButtons.push(JSON.parse(data));
    }

    if (event === 'edit_proposed') {
        // An edit reached the confirm gate. Show an expandable pill with the
        // full args it tried (action/path/anchor/content). This fires whether
        // or not the edit is applicable — on auto-reject an edit_rejected pill
        // follows; on success the approval modal opens.
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        appendEditPill(aDiv, info);
    }

    if (event === 'edit_rejected') {
        // The gate auto-rejected an invalid edit (bad/duplicate anchor) and
        // asked the model to retry. Show a distinct failed pill with the reason.
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        appendEditRejectPill(aDiv, info);
    }

    if (event === 'confirm_required') {
        // A confirm-required tool gated the turn. kind:"command" -> the command
        // modal (coding mode); otherwise the edit modal. Both end the turn
        // server-side with the call unanswered and drive /respond to resume.
        const payload = typeof data === 'string' ? JSON.parse(data) : data;
        if (payload.kind === 'command') {
            handleCommandConfirm(payload);
        } else {
            handleConfirmRequired(payload);
        }
    }

    if (event === 'command_proposed') {
        // A run_command reached the gate. Show it in the transcript as a pill.
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        appendPill(aDiv, `$ ${info.command || ''}`, 'done');
    }

    if (event === 'command_result') {
        // An approved command ran (resume path). Render its output as its own
        // block so it lands in document order, not merged into a pill group.
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        renderCommandResultBlock(aDiv, info.command || '', info.result || '');
    }

    if (event === 'command_rejected') {
        // Validation auto-rejected a command before the user saw it. Render as a
        // command-result block (consistent with run / user-reject outcomes).
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        renderCommandResultBlock(aDiv, info.command || '', `✗ blocked by validation: ${info.error || 'invalid'}`);
    }

    if (event === 'attempt_completion') {
        // The coding agent finished. Render the summary as a distinct markdown
        // completion block below the transcript — the agent's real conclusion,
        // not a tool-plumbing pill.
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        renderCompletionBlock(aDiv, info.summary || 'Task complete.');
    }

    if (event === 'ask_followup') {
        interruptThinking(state);
        const info = typeof data === 'string' ? JSON.parse(data) : data;
        renderFollowupBlock(aDiv, info.question || '');
    }

    if (event === 'subagent_start' || event === 'subagent_token' ||
        event === 'subagent_tool' || event === 'subagent_tool_result' ||
        event === 'subagent_digest' || event === 'subagent_failed') {
        // Live subagent activity → the slide-out panel. Each payload carries a
        // tool_call_id keying its card. subagent_start auto-opens the panel.
        const payload = typeof data === 'string' ? JSON.parse(data) : data;
        handleSubagentEvent(event, payload);
    }

    if (event === 'plan_update') {
        const { plan } = JSON.parse(data);
        const aBody = aDiv.querySelector('.msg-body');
        // Remove any existing plan tracker in this message
        const existing = aBody.querySelector('.plan-tracker');
        if (existing) existing.remove();

        const tracker = document.createElement('div');
        tracker.className = 'plan-tracker';

        const header = document.createElement('div');
        header.className = 'plan-tracker-header';
        header.textContent = `📋 ${plan.goal}`;
        tracker.appendChild(header);

        plan.steps.forEach((step, i) => {
            const stepEl = document.createElement('div');
            let cls = 'pending';
            if (step.status === 'done') cls = 'done';
            else if (step.status === 'failed') cls = 'failed';
            else if (i === plan.current_step) cls = 'current';
            stepEl.className = `plan-tracker-step ${cls}`;
            stepEl.innerHTML = `<span class="plan-step-icon"></span> <span>${step.description}</span>`;
            tracker.appendChild(stepEl);
        });

        aBody.appendChild(tracker);
    }

    if (event === 'skill_start') {
        const info = JSON.parse(data);
        const aBody = aDiv.querySelector('.msg-body');
        const progressEl = document.createElement('div');
        progressEl.className = 'skill-progress';
        progressEl.id = 'skill-progress-active';

        const header = document.createElement('div');
        header.className = 'skill-progress-header';
        header.textContent = `⚡ ${info.name}`;
        progressEl.appendChild(header);

        // Pre-render step placeholders
        for (let i = 0; i < info.total_steps; i++) {
            const stepEl = document.createElement('div');
            stepEl.className = 'skill-progress-step pending';
            stepEl.dataset.index = i;
            stepEl.innerHTML = `<span class="step-icon"></span> <span class="step-label">step ${i + 1}</span>`;
            progressEl.appendChild(stepEl);
        }

        aBody.appendChild(progressEl);
    }

    if (event === 'skill_step') {
        const info = JSON.parse(data);
        const progressEl = document.getElementById('skill-progress-active');
        if (progressEl) {
            const stepEl = progressEl.querySelector(`[data-index="${info.step_index}"]`);
            if (stepEl) {
                stepEl.className = `skill-progress-step ${info.status}`;
                const label = stepEl.querySelector('.step-label');
                if (label) {
                    if (info.status === 'running') {
                        label.textContent = `${info.step_id} — running...`;
                    } else if (info.status === 'thinking') {
                        label.textContent = `${info.step_id} — thinking...`;
                    } else if (info.status === 'done') {
                        label.textContent = `${info.step_id} — done`;
                    }
                }
            }
        }
    }

    if (event === 'skill_complete') {
        const progressEl = document.getElementById('skill-progress-active');
        if (progressEl) {
            progressEl.removeAttribute('id');
            const header = progressEl.querySelector('.skill-progress-header');
            if (header) {
                const info = JSON.parse(data);
                header.textContent = `✓ ${info.name} — ${info.steps_completed} steps completed`;
            }
        }
    }

    if (event === 'done') {
        flushStreamingMarkdown();
        const info = JSON.parse(data);
        if (state.cursor && state.cursor.parentNode) state.cursor.remove();
        const aBody = aDiv.querySelector('.msg-body');

        // Final math typeset pass — done once here rather than per-token.
        if (mdDiv) renderMath(mdDiv);
        // Sequential (coding) mode: typeset each sequential text + completion
        // block (the single mdDiv is hidden/empty in that mode).
        if (state.sequential) {
            aDiv.querySelectorAll('.coding-text-block, .completion-body').forEach(el => renderMath(el));
        }
        // Also typeset any thinking blocks now that streaming is complete.
        aDiv.querySelectorAll('.thinking-content').forEach(el => renderMath(el));

        const stats = [];
        if (info.searches_used > 0) stats.push(`${info.searches_used} search${info.searches_used !== 1 ? 'es' : ''}`);
        if (info.emails_used > 0) stats.push(`${info.emails_used} email${info.emails_used !== 1 ? 's' : ''}`);
        if (info.tools_used > 0) stats.push(`${info.tools_used} total tool call${info.tools_used !== 1 ? 's' : ''}`);

        if (stats.length > 0) {
            const meta = document.createElement('div');
            meta.className = 'meta';
            meta.textContent = stats.join(', ') + ' used';
            aBody.appendChild(meta);
        }

        if (state.ollamaStats) {
            appendOllamaStats(aBody, state.ollamaStats);
        }

        if (state.linkCards.length > 0) {
            const tray = document.createElement('div');
            tray.className = 'link-card-tray';
            state.linkCards.forEach(card => renderLinkCard(tray, card));
            aBody.appendChild(tray);
        }

        if (state.actionButtons.length > 0) {
            const tray = document.createElement('div');
            tray.className = 'action-button-tray';
            state.actionButtons.forEach(action => renderActionButton(tray, action));
            aBody.appendChild(tray);
        }

        document.dispatchEvent(new CustomEvent('conversations-updated'));
    }
}
