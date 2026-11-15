export function escHtml(s) {
    return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

export function setStatus(ok, text) {
    const dot = document.getElementById('status-dot');
    if (dot) {
        dot.className = 'dot' + (ok ? ' green' : '');
    }
    const statusText = document.getElementById('status-text');
    if (statusText) {
        statusText.textContent = text;
    }
}

export function showToast(msg) {
    const t = document.getElementById('toast');
    if (t) {
        t.textContent = msg;
        t.classList.add('show');
        setTimeout(() => t.classList.remove('show'), 2000);
    }
}

/**
 * Robust scroll to bottom with a check to see if the user was already at the bottom.
 */
export function scrollToBottom(container, force = false) {
    if (!container) return;

    const threshold = 30; // pixels from bottom to be considered "at bottom"
    const isAtBottom = container.scrollHeight - container.scrollTop - container.clientHeight <= threshold;

    if (force || isAtBottom) {
        // A forced scroll re-engages the stick-to-bottom follower so streaming
        // keeps pinning after a new turn, even if the user had scrolled up.
        if (force) container.dispatchEvent(new CustomEvent('stick-to-bottom'));
        requestAnimationFrame(() => {
            container.scrollTop = container.scrollHeight;
        });
    }
}
