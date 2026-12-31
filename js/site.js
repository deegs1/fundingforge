// Home page only: plays the funder search once. Every page works without this file.
// Sample listings are invented.
(() => {
    const WHY = ['By invitation', 'US programs', 'Same grantees every year', 'One state', 'Deadline passed', 'No salaries', 'US nonprofit status required', 'Must know a board member', 'Universities', 'Match required'];
    const KEEP = ['Open to new grantees', 'Rolling deadline', 'Accepts letters by mail', 'Funds Central America', 'Funds schools abroad', 'Supports several years', 'Funds clean water', 'Covers staff salaries', 'Funds rural health', 'Small teams welcome'];
    const LAST = [0, 3, 7]; // the three that get a full report
    let cleanup = () => {};

    function start() {
        cleanup();
        const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
        const run = $('.run'), wall = $('.wall');
        if (!run) return;
        const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
        let stage = 1, shift = 0, raf = 0, timer = 0, items = [];

        // Funder search
        function build() {
            const seq = [];
            let r = 7;
            for (let i = 0; i < 420; i++) {
                let k;
                do { r = (r * 1103515245 + 12345) % 2147483648; k = Math.floor(r / 65536) % WHY.length; } while (k === seq[i - 1] || k === seq[i - 2]);
                seq.push(k);
            }
            run.innerHTML = seq.map(k => `<span>${WHY[k]}</span> `).join('');
            items = [...run.children];
            const view = wall.clientHeight, lh = parseFloat(getComputedStyle(run).lineHeight);
            const end = () => Math.max(0, Math.ceil((run.offsetHeight - view) / lh) * lh);
            shift = end();
            const vis = items.filter(e => e.offsetTop >= shift + lh && e.offsetTop + lh * 3 <= shift + view);
            KEEP.forEach((k, i) => { const e = vis[Math.floor((i + .5) * vis.length / KEEP.length)]; if (e) { e.textContent = k; e.dataset.keep = i; } });
            shift = Math.min(end(), Math.floor(Math.min(...items.filter(e => e.dataset.keep).map(e => e.offsetTop)) / lh) * lh - lh);
        }
        function paint(p) {
            run.style.transform = `translateY(${-shift * p}px)`;
            const edge = items.length * p * 1.02;
            items.forEach((e, i) => {
                const n = e.dataset.keep, fin = LAST.includes(+n);
                if (n === undefined) e.classList.toggle('x', i < edge && stage > 1);
                else {
                    e.classList.toggle('keep', stage > 1 && p >= 1 && (stage < 3 || fin));
                    e.classList.toggle('x', stage > 2 && !fin);
                    e.classList.toggle('last', stage > 2 && fin);
                }
            });
        }
        const tabs = () => $$('.tabs div').forEach(b => b.classList.toggle('on', +b.dataset.s === stage));
        const stop = () => { cancelAnimationFrame(raf); clearTimeout(timer); };
        const show = s => { stop(); stage = s; tabs(); paint(1); };
        function play() {
            if (still || document.hidden) return show(3);
            stage = 1; tabs(); paint(0); stage = 2;
            const t0 = performance.now() + 700, D = 2600;
            const f = t => {
                const x = Math.max(0, Math.min(1, (t - t0) / D));
                paint(x < .5 ? 2 * x * x : 1 - (2 - 2 * x) ** 2 / 2);
                if (x < 1) raf = requestAnimationFrame(f);
                else { show(2); timer = setTimeout(() => show(3), 1300); }
            };
            raf = requestAnimationFrame(f);
        }
        let w0 = innerWidth;
        const resize = () => { if (innerWidth !== w0) { w0 = innerWidth; build(); show(3); } };
        addEventListener('resize', resize);
        let live = true;
        cleanup = () => { live = false; stop(); removeEventListener('resize', resize); };
        build();
        play();
        document.fonts?.ready.then(() => { if (live) { build(); if (stage === 3) show(3); } });
    }
    window.startPage = start;
    start();
})();
