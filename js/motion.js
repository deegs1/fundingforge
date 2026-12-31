// Scroll motion. Content is hidden only by this script, so every page reads normally without it.
// Each effect plays once. Visitors who ask for reduced motion see the page with none of it.
(() => {
    let io = null;
    // Things enter from the side of the page they sit on. [selector, direction, one after another]
    const RULES = [
        ['.say > *, .hero h1, .hero .lead', 'left', true],
        ['.how, .intro > img', 'right'],
        ['.raised', 'left'],
        ['.said > img', 'left'],
        ['.said > div', 'fade'],
        ['.pair .panel:first-child, .me:not(.intro) > img', 'left'],
        ['.pair .panel:last-child', 'right'],
        ['.band h2', 'left'],
        ['.service h2 + p, .end .lead, .end .mail', 'left'],
        ['.service .panel, .end form, .ask .btn', 'right'],
        ['.bio li, .asks li, tbody tr, thead tr', 'right', true],
        ['.story p', 'up']
    ];

    function count(el) {
        const text = el.textContent, end = +text.replace(/\D/g, ''), t0 = performance.now(), D = 1300;
        el.style.display = 'inline-block';
        el.style.minWidth = el.getBoundingClientRect().width + 'px';
        const step = t => {
            const x = Math.min(1, Math.max(0, (t - t0) / D));
            el.textContent = x < 1 ? '$' + (Math.round(end * (1 - (1 - x) ** 3) / 1000) * 1000).toLocaleString('en-US') : text;
            if (x < 1 && el.isConnected) requestAnimationFrame(step);
        };
        step(t0);
    }

    function start() {
        io?.disconnect();
        if (!('IntersectionObserver' in window) || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
        const seen = new Set();
        io = new IntersectionObserver(entries => {
            for (const e of entries) {
                // Also show anything already scrolled past, such as after a jump to a section
                if (!e.isIntersecting && e.boundingClientRect.top > 0) continue;
                io.unobserve(e.target);
                e.target.classList.add('in');
                const n = e.target.matches('.raised') && e.target.querySelector('b');
                if (n) count(n);
            }
        }, { rootMargin: '0px 0px -8% 0px' });
        for (const [selector, from, inTurn] of RULES) {
            const turn = new Map();
            document.querySelectorAll(selector).forEach(el => {
                if (seen.has(el)) return;
                seen.add(el);
                const i = turn.get(el.parentNode) || 0;
                turn.set(el.parentNode, i + 1);
                el.classList.add('move', 'from-' + from);
                if (inTurn) el.style.setProperty('--wait', Math.min(i, 5) * 90 + 'ms');
                io.observe(el);
            });
        }
    }
    // Lets iPhones show the pressed state of buttons and rows
    document.addEventListener('touchstart', () => {}, { passive: true });
    window.startMotion = start;
    start();
})();
