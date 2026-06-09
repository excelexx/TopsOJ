// Gently steers the hero's interactive gradient blob toward the pointer.
// Skipped entirely for users who prefer reduced motion.
document.addEventListener('DOMContentLoaded', () => {
    const interBubble = document.querySelector('.interactive');
    if (!interBubble) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    let curX = 0;
    let curY = 0;
    let tgX = 0;
    let tgY = 0;
    let raf = null;

    function move() {
        curX += (tgX - curX) / 24;
        curY += (tgY - curY) / 24;
        interBubble.style.transform = `translate(${Math.round(curX)}px, ${Math.round(curY)}px)`;
        // Stop scheduling frames once the blob has settled on its target.
        if (Math.abs(tgX - curX) > 0.5 || Math.abs(tgY - curY) > 0.5) {
            raf = requestAnimationFrame(move);
        } else {
            raf = null;
        }
    }

    window.addEventListener('mousemove', (event) => {
        tgX = event.clientX;
        tgY = event.clientY;
        if (raf === null) {
            raf = requestAnimationFrame(move);
        }
    }, { passive: true });
});
