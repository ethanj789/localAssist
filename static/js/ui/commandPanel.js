import { API } from '../constants.js';
import { showToast } from '../utils/dom.js';
import { respondToPendingEdit, currentConversationId } from '../api/chat.js';

// ─── Pending command confirm (coding mode) ──────────────────────────────────
//
// Mirrors editPanel.js, for the run_command confirm variant. The break-and-
// resume flow is identical (the same /respond endpoint + resume path); only the
// rendering differs — a command + resolved cwd instead of a diff. Commands are
// NEVER auto-approved (unlike edits): every command is confirmed by a human.
//
// Payload shape (from the `confirm_required` SSE with kind:"command", and GET
// /pending_edit): { toolCallId, conversation_id, kind:"command", tool,
//   command: { command, cwd } }
let pendingCommand = null;

export function hasPendingCommand() {
    return pendingCommand !== null;
}

export function initCommandPanel() {
    const panel = document.getElementById('command-panel');
    if (!panel) return;
    const approveBtn = document.getElementById('btn-approve-command');
    const rejectBtn = document.getElementById('btn-reject-command');
    if (approveBtn) approveBtn.addEventListener('click', () => resolvePending('approve'));
    if (rejectBtn) rejectBtn.addEventListener('click', () => resolvePending('reject'));
}

/** Handle a `confirm_required` SSE of kind:"command". */
export function handleCommandConfirm(data) {
    showCommandConfirm(data);
    showToast('Command proposed — review before running');
}

function showCommandConfirm(data) {
    pendingCommand = data;

    const reasonEl = document.getElementById('command-reject-reason');
    if (reasonEl) reasonEl.value = '';

    const cmd = (data.command && data.command.command) || '';
    const cwd = (data.command && data.command.cwd) || '(repo root)';

    const cwdEl = document.getElementById('command-cwd');
    if (cwdEl) cwdEl.textContent = 'cwd: ' + cwd;

    const textEl = document.getElementById('command-text');
    if (textEl) textEl.textContent = cmd;

    const approveBtn = document.getElementById('btn-approve-command');
    const rejectBtn = document.getElementById('btn-reject-command');
    if (approveBtn) approveBtn.disabled = false;
    if (rejectBtn) rejectBtn.disabled = false;

    const panel = document.getElementById('command-panel');
    if (panel) panel.classList.add('open');

    setInputPending(true);
}

async function resolvePending(decision) {
    if (!pendingCommand) return;

    const { toolCallId } = pendingCommand;
    const conversationId = pendingCommand.conversation_id || currentConversationId;

    let reason = null;
    if (decision === 'reject') {
        const reasonEl = document.getElementById('command-reject-reason');
        reason = reasonEl ? reasonEl.value.trim() || null : null;
    }

    const approveBtn = document.getElementById('btn-approve-command');
    const rejectBtn = document.getElementById('btn-reject-command');
    if (approveBtn) approveBtn.disabled = true;
    if (rejectBtn) rejectBtn.disabled = true;

    showToast(decision === 'approve' ? 'Command approved — running' : 'Command rejected');

    clearPendingCommand();

    const started = await respondToPendingEdit(conversationId, toolCallId, decision, reason);
    if (!started) {
        await loadPendingCommand(conversationId);
    }
}

/**
 * Restore a durable pending command for a conversation (chat open / reload).
 * The server's GET /pending_edit returns the pending confirm payload regardless
 * of kind; we only render it here when kind === "command".
 */
export async function loadPendingCommand(conversationId) {
    if (!conversationId) { clearPendingCommand(); return; }
    try {
        const res = await fetch(`${API}/pending_edit/${conversationId}`);
        if (!res.ok) { clearPendingCommand(); return; }
        const data = await res.json();
        if (data && data.toolCallId && data.kind === 'command') {
            showCommandConfirm(data);
        } else {
            clearPendingCommand();
        }
    } catch (e) {
        console.warn('Failed to load pending command:', e);
        clearPendingCommand();
    }
}

export function clearPendingCommand() {
    pendingCommand = null;
    const panel = document.getElementById('command-panel');
    if (panel) panel.classList.remove('open');
    setInputPending(false);
}

function setInputPending(pending) {
    document.body.classList.toggle('edit-pending', pending);
    const input = document.getElementById('user-input');
    const sendBtn = document.getElementById('send-btn');
    if (input) {
        input.disabled = pending;
        input.placeholder = pending
            ? 'Approve or reject the pending command to continue...'
            : 'ask something...';
    }
    if (sendBtn && pending) sendBtn.disabled = true;
    else if (sendBtn && !pending) sendBtn.disabled = false;
}
