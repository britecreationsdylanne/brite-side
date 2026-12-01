/* BriteSide's mark slot (D81-02; LOGO-APPLY, D78-2825): the one place the product draws its mark.
 * One source (SRC) in named parts; the symbols under #bsMarkDefs, the live copies, the word, the
 * lockup and BriteSide's own avatar all derive from it. The source is the approved 3D house:
 * it IS the logo everywhere (Required 2026-10-30), so every cut draws the approved render itself as
 * a picture, never redrawn.
 * local-only/tools/brand_kit.py writes the KIT-ASSETS block and the signatures line; nothing else.
 * The FIRST synchronous script in <body>, one copy, never inlined. uicheck's MARKSLOT scan reads
 * its needles from SRC.signatures.
 *
 * Every cut supplies these groups in this order (an empty one is allowed, a missing one is not):
 *   mk-glow    the light pool behind the vessel
 *   mk-body    the vessel; never rotates (sways about baseAt, at most 3deg)
 *   mk-glass   the sheen's clip (<clipPath id="mk-clip"> on the two walls, never the doorway)
 *   mk-flame   lights, <g class="mk-flame" data-at="x y">, the first primary; empty today, the
 *              light is in the picture and the groups carry the anchors DS-21c moves
 *   mk-orbit   sparks that may drift while the vessel never does
 *   mk-motes   up to three small lights that rise from the primary flame
 *   mk-floor   a floor light in hero cuts
 *   mk-spirit  the mascot's seat: seat() places its PNG here; it is never drawn in code
 * Cost rule: the full and icon cuts may carry filters; tiny, flat and mono never do.
 */
(function () {
    'use strict';
    var NS = 'http://www.w3.org/2000/svg';
    var PARTS = ['mk-glow', 'mk-body', 'mk-glass', 'mk-flame', 'mk-orbit', 'mk-motes', 'mk-floor', 'mk-spirit'];
    var CUTS = ['full', 'icon', 'icon-light', 'tiny', 'flat', 'mono'];

    // THE SOURCE. Nothing here repaints the art (Required 2026-10-24: approved, nothing on it changes).
    // The box is 1536 square, the house's own width, 32 units of air above and below.
    /* KIT-ASSETS begin */
    // Written by brand_kit.py, never by hand: the two pictures, the word's paths, the invisible parts for the animation.
    var HOUSE = 'data:image/webp;base64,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';
    var TILE = 'data:image/webp;base64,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';
    var WORD = '<g transform="translate(-110.7 -14.8)">\n\t<path class="brite" d="M138.7,31.4c3.2,3.2,4.7,7,4.7,11.6c0,4.6-1.6,8.4-4.7,11.6c-3.1,3.2-6.9,4.7-11.3,4.7\n\t\t\tc-5.5,0-9.7-2.3-12.6-6.9v6.1h-4.1V14.9h4.1v18.6c2.9-4.6,7-6.9,12.6-6.9C131.8,26.6,135.6,28.2,138.7,31.4z M127.1,55.3\n\t\t\tc3.4,0,6.4-1.2,8.7-3.6c2.4-2.4,3.6-5.4,3.6-8.8c0-3.4-1.2-6.4-3.6-8.7c-2.4-2.4-5.3-3.6-8.7-3.6c-3.4,0-6.4,1.2-8.7,3.6\n\t\t\tc-2.4,2.4-3.6,5.3-3.6,8.7c0,3.4,1.2,6.4,3.6,8.8C120.7,54.1,123.6,55.3,127.1,55.3z"/>\n\t<path class="brite" d="M152.1,32.6c1.9-3.8,5.2-5.7,9.9-5.7v4c-5.7,0-9.9,3.2-9.9,10.4v17.3h-4.1V27.4h4.1V32.6z"/>\n\t<path class="brite" d="M165.3,19.9c-1.2-1.2-1.2-3.1,0-4.2c1.2-1.2,3.1-1.2,4.2,0c1.2,1.2,1.2,3.1,0,4.2\n\t\t\tC168.4,21.1,166.5,21.1,165.3,19.9z M165.4,58.6V27.4h4.1v31.2H165.4z"/>\n\t<path class="brite" d="M192.6,31.4h-9v18.9c0,5.4,3,4.9,9,4.7v3.6c-8.7,1.3-13.1-1.1-13.1-8.3V31.4h-6.5v-4h6.5v-7.5l4.1-1.2v8.7h9\n\t\t\tV31.4z"/>\n\t<path class="brite" d="M221.3,31.6c2.9,3.2,4.3,7.1,4.3,11.5c0,0.4-0.1,1.1-0.1,1.9h-27.4c0.8,6.3,5.7,10.3,12.4,10.3\n\t\t\tc4.7,0,8.3-2.1,10-5.3l3.6,2.1c-2.7,4.4-7.7,7.2-13.7,7.2c-4.9,0-8.9-1.6-12-4.6c-3.1-3.1-4.6-7-4.6-11.7c0-4.7,1.5-8.5,4.6-11.7\n\t\t\tc3.1-3.1,6.9-4.7,11.7-4.7C214.8,26.6,218.5,28.3,221.3,31.6z M198.1,41h23.3c-0.4-3.3-1.7-5.9-3.8-7.7s-4.6-2.7-7.4-2.7\n\t\t\tC203.7,30.6,198.9,34.9,198.1,41z"/>\n\t<path class="side" d="M233.556,35.547C233.556,32.367 236.549,30.621 240.103,30.621C243.907,30.621 246.401,32.055 247.586,34.986L251.015,32.991C249.207,29.062 245.154,26.631 240.103,26.631C237.048,26.631 234.491,27.504 232.434,29.187C230.438,30.871 229.441,32.991 229.441,35.547C229.441,42.282 235.988,43.716 241.226,45.025C244.78,45.96 247.648,47.519 247.648,50.325C247.648,53.755 244.53,55.314 240.477,55.314C236.3,55.314 233.119,53.318 231.935,50.076L228.443,52.134C230.126,56.374 234.491,59.304 240.477,59.304C243.782,59.304 246.526,58.494 248.583,56.81C250.703,55.127 251.763,53.006 251.763,50.325C251.763,43.591 245.216,42.157 239.978,40.847C236.424,39.912 233.556,38.353 233.556,35.547z"/>\n\t<path class="side" transform="translate(90.756 0)" d="M165.3,19.9c-1.2-1.2-1.2-3.1,0-4.2c1.2-1.2,3.1-1.2,4.2,0c1.2,1.2,1.2,3.1,0,4.2\n\t\t\tC168.4,21.1,166.5,21.1,165.3,19.9z M165.4,58.6V27.4h4.1v31.2H165.4z"/>\n\t<path class="side" transform="matrix(-1 0 0 1 408.475 0)" d="M138.7,31.4c3.2,3.2,4.7,7,4.7,11.6c0,4.6-1.6,8.4-4.7,11.6c-3.1,3.2-6.9,4.7-11.3,4.7\n\t\t\tc-5.5,0-9.7-2.3-12.6-6.9v6.1h-4.1V14.9h4.1v18.6c2.9-4.6,7-6.9,12.6-6.9C131.8,26.6,135.6,28.2,138.7,31.4z M127.1,55.3\n\t\t\tc3.4,0,6.4-1.2,8.7-3.6c2.4-2.4,3.6-5.4,3.6-8.8c0-3.4-1.2-6.4-3.6-8.7c-2.4-2.4-5.3-3.6-8.7-3.6c-3.4,0-6.4,1.2-8.7,3.6\n\t\t\tc-2.4,2.4-3.6,5.3-3.6,8.7c0,3.4,1.2,6.4,3.6,8.8C120.7,54.1,123.6,55.3,127.1,55.3z"/>\n\t<path class="side" transform="translate(108.679 0)" d="M221.3,31.6c2.9,3.2,4.3,7.1,4.3,11.5c0,0.4-0.1,1.1-0.1,1.9h-27.4c0.8,6.3,5.7,10.3,12.4,10.3\n\t\t\tc4.7,0,8.3-2.1,10-5.3l3.6,2.1c-2.7,4.4-7.7,7.2-13.7,7.2c-4.9,0-8.9-1.6-12-4.6c-3.1-3.1-4.6-7-4.6-11.7c0-4.7,1.5-8.5,4.6-11.7\n\t\t\tc3.1-3.1,6.9-4.7,11.7-4.7C214.8,26.6,218.5,28.3,221.3,31.6z M198.1,41h23.3c-0.4-3.3-1.7-5.9-3.8-7.7s-4.6-2.7-7.4-2.7\n\t\t\tC203.7,30.6,198.9,34.9,198.1,41z"/>\n</g>';
    var WALL_L = 'M18.95 1479.55 L26.54 1480.68 L359.71 1480.68 L359.71 694.15 L360.37 689.08 L362.32 684.37 L367.35 678.62 L760.03 376.26 L765.16 373.85 L769.00 373.65 L769.00 32.84 L755.69 33.72 L743.65 36.39 L732.12 40.78 L719.30 48.18 L35.24 527.02 L20.68 540.07 L9.64 556.21 L2.75 574.50 L0.41 593.92 L0.41 1454.55 L1.53 1462.13 L6.34 1471.12 L12.02 1476.27 Z';
    var WALL_R = 'M1517.05 1479.55 L1523.98 1476.27 L1529.66 1471.12 L1534.47 1462.13 L1535.59 1454.55 L1535.59 593.92 L1533.25 574.50 L1526.36 556.21 L1515.32 540.07 L1500.76 527.02 L816.70 48.18 L806.11 41.85 L794.71 37.13 L782.74 34.11 L768.00 32.83 L768.00 373.54 L770.84 373.85 L775.97 376.26 L1168.65 678.62 L1173.68 684.37 L1175.63 689.08 L1176.29 694.15 L1176.29 1480.68 L1509.46 1480.68 Z';
    var SILHOUETTE = 'M9.96 1474.74 L16.54 1478.69 L26.54 1480.68 L1509.46 1480.68 L1517.05 1479.55 L1523.98 1476.27 L1529.66 1471.12 L1532.51 1466.86 L1535.09 1459.64 L1535.59 1454.55 L1535.59 593.92 L1535.00 584.14 L1532.63 572.13 L1529.46 562.87 L1523.97 551.93 L1513.68 538.25 L1500.76 527.02 L812.57 45.46 L801.63 39.77 L789.98 35.72 L777.86 33.40 L768.00 32.83 L755.69 33.72 L746.02 35.72 L734.37 39.77 L723.43 45.46 L35.24 527.02 L27.57 533.11 L19.09 541.93 L8.54 558.40 L2.20 576.89 L0.41 593.92 L0.41 1454.55 L2.40 1464.55 L6.34 1471.12 Z';
    var D_DOORWAY = 'M349.91 1480.68 L1186.09 1480.68 L1186.09 684.44 L1184.58 676.90 L1181.99 672.45 L1178.33 668.82 L773.48 362.28 L768.00 361.08 L765.20 361.38 L760.11 363.73 L357.67 668.82 L354.01 672.45 L351.42 676.90 L349.91 684.44 Z';
    var D_OPEN = 'M835.84 1480.68 L836.41 409.61 L775.89 363.73 L773.48 362.28 L768.00 361.08 L762.52 362.28 L760.11 363.73 L357.67 668.82 L354.01 672.45 L351.42 676.90 L349.91 684.44 L349.91 1480.68 Z';
    var FREE_EDGE = [[836.3, 615.34], [835.91, 1349.07]];
    var FLAMES = [[768.0, 652.6], [1063.9, 799.0], [933.0, 1070.4]];   // the doorway's light, then the door's two gold-dust sparkles
    /* KIT-ASSETS end */
    // D78-2829: THE BAR'S SIZE, one constant: the house's height in px. Its square (ink 1448 of 1536), the word's
    // em and the gap follow it, here and on the server's pages (brand_kit.py reads this line).
    var BAR_HOUSE = 28;
    function bar(n, d) { return +(BAR_HOUSE * n / d).toFixed(2); }
    var STAR4 = 'M22 12L18.42 10.58 15.56 8.44 13.42 5.58 12 2 10.58 5.58 8.44 8.44 5.58 10.58 2 12 5.58 13.42 8.44 15.56 10.58 18.42 12 22 13.42 18.42 15.56 15.56 18.42 13.42Z';   // the door's gold-dust sparkle, a 24-unit box
    var REST = '<g class="mk-orbit"></g><g class="mk-motes"></g><g class="mk-floor"></g><g class="mk-spirit"></g>';
    function flame(at) { return '<g class="mk-flame" data-at="' + at[0] + ' ' + at[1] + '"></g>'; }
    function house() {
        return '<g class="mk-glow"></g>' +
            '<g class="mk-body"><image class="mk-b0" href="' + HOUSE + '" x="0" y="0" width="1536" height="1536" preserveAspectRatio="none"></image></g>' +
            '<g class="mk-glass"><clipPath id="mk-clip"><path d="' + WALL_L + '"></path><path d="' + WALL_R + '"></path></clipPath></g>' +
            FLAMES.map(flame).join('') + REST;
    }
    // the approved dark render whole, with 22 percent corners, for a place that needs its own ground
    function tile() {
        return '<g class="mk-glow"></g>' +
            '<g class="mk-body"><image class="mk-b0" href="' + TILE + '" x="0" y="0" width="1536" height="1536" preserveAspectRatio="none" clip-path="url(#mk-clip)"></image></g>' +
            '<g class="mk-glass"><clipPath id="mk-clip"><rect width="1536" height="1536" rx="338"></rect></clipPath></g>' +
            flame(FLAMES[0]) + REST;
    }
    var SRC = {
        name: 'glass-door-house-3d',
        box: '0 0 1536 1536',
        flameAt: FLAMES[0].slice(),
        baseAt: [768, 1480],           // the walls' feet, on the axis
        turns: false,
        symmetry: 0,
        loader: 'doorlight',           // the D83 loader's name; a house never turns
        signatures: ['M18.95 1479.55 L26', 'AAAQAAAAvwAAvwAAQUxQSGwDAAABDjra/qeRJJWrhlNm5oyZ', 'M22 12L18.42 10.58'],
        spiritAt: null,
        spiritSize: 0,
        motif: null,
        wow: false,                    // DS-21c sets it
        cuts: {
            full: house,
            icon: house,
            // never recoloured for a light ground
            'icon-light': house,
            tiny: house,               // the favicon is a prerendered file (static/brand/favicon-*.png)
            flat: tile,                // BriteSide's own avatar
            // Required 2026-10-24: the other versions are kept on standby. The one-colour cut stays in
            // local-only/brand/briteside-logo/approved/; no call shows it.
            mono: house
        },
        // BriteCo's wordmark: CSS paints it, no spark follows it
        word: { brite: ['#282D3E', 400], side: ['#008182', 400], spark: null },
        // the ornaments' spark
        spark: { d: STAR4, fill: '#F2B33D' },
        // the Doorlight's parts (D83-02), kept ready; verify ignores them
        doorway: { full: D_DOORWAY, open: D_OPEN, centre: FLAMES[0].slice(), free_edge: FREE_EDGE },
        silhouette: SILHOUETTE         // a whole-house mask for DS-21c
    };

    function defsEl() { return document.getElementById('bsMarkDefs'); }
    // #bsMarkDefs: one hidden svg holding every cut as <symbol id="mk-<cut>">
    function defs() {
        var d = defsEl();
        if (d) return d;
        d = document.createElementNS(NS, 'svg');
        d.id = 'bsMarkDefs';
        d.setAttribute('width', '0');
        d.setAttribute('height', '0');
        d.setAttribute('aria-hidden', 'true');
        d.setAttribute('focusable', 'false');
        d.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden;pointer-events:none';
        CUTS.forEach(function (cut) {
            var s = document.createElementNS(NS, 'symbol');
            s.id = 'mk-' + cut;
            s.setAttribute('viewBox', SRC.box);
            s.innerHTML = SRC.cuts[cut]().replace(/id="mk-clip"/g, 'id="mk-clip-' + cut + '"').replace(/url\(#mk-clip\)/g, 'url(#mk-clip-' + cut + ')');
            d.appendChild(s);
        });
        (document.body || document.documentElement).insertBefore(d, (document.body || document.documentElement).firstChild);
        return d;
    }
    function svgEl(size, cls) {
        var s = document.createElementNS(NS, 'svg');
        s.setAttribute('viewBox', SRC.box);
        s.setAttribute('width', String(size));
        s.setAttribute('height', String(size));
        s.setAttribute('aria-hidden', 'true');
        s.setAttribute('focusable', 'false');
        s.setAttribute('class', 'bs-mark' + (cls ? ' ' + cls : ''));
        return s;
    }
    function cutOf(cut) {
        if (!SRC.cuts[cut]) throw new Error('bsMark: no cut named ' + cut);
        return cut;
    }

    // The contract check a source must pass; returns the list of problems, [] is clean.
    function verify(src) {
        src = src || SRC;
        if (!src.cuts || typeof src.cuts !== 'object') return ['no cuts'];
        var probs = [];
        CUTS.forEach(function (cut) {
            if (typeof src.cuts[cut] !== 'function') { probs.push('cut ' + cut + ' missing'); return; }
            var t = document.createElementNS(NS, 'svg');
            t.innerHTML = src.cuts[cut]();
            var top = [].slice.call(t.children).filter(function (e) { return e.tagName === 'g' && /\bmk-/.test(e.getAttribute('class') || ''); })
                .map(function (e) { return (e.getAttribute('class').match(/\bmk-[a-z]+/) || [''])[0]; });
            PARTS.forEach(function (p) { if (top.indexOf(p) < 0) probs.push(cut + ': group ' + p + ' missing'); });
            var order = top.filter(function (p, i) { return top.indexOf(p) === i; });
            if (order.join(' ') !== PARTS.filter(function (p) { return order.indexOf(p) >= 0; }).join(' ')) probs.push(cut + ': the groups are out of order (' + order.join(', ') + ')');
            var flames = t.querySelectorAll('g.mk-flame');
            if (!flames.length) probs.push(cut + ': no flame');
            [].forEach.call(flames, function (f) { if (!/^-?[\d.]+ -?[\d.]+$/.test(f.getAttribute('data-at') || '')) probs.push(cut + ': a flame without data-at'); });
            if (t.querySelectorAll('g.mk-motes > *').length > 3) probs.push(cut + ': more than three motes');
            if ((cut === 'tiny' || cut === 'flat' || cut === 'mono') && t.querySelector('filter, [filter]')) probs.push(cut + ': carries a filter');
            if (src.wow && (cut === 'full' || cut === 'icon') && !t.querySelector('clipPath#mk-clip')) probs.push(cut + ': no mk-clip for the glint');
        });
        if (!Array.isArray(src.flameAt) || src.flameAt.length !== 2) probs.push('flameAt missing');
        if (!Array.isArray(src.baseAt) || src.baseAt.length !== 2) probs.push('baseAt missing');
        if (src.turns && !src.symmetry) probs.push('turns without symmetry');
        if (!src.turns && src.loader === 'turn') probs.push('a loader that turns a vessel');
        if (!Array.isArray(src.signatures) || !src.signatures.length) probs.push('no signatures for MARKSLOT');
        if (src.spiritAt && !(src.spiritSize > 0)) probs.push('a spirit seat without its width');
        return probs;
    }

    var _html = {};   // the strings, cached per row of long lists
    var bsMark = {
        name: SRC.name, box: SRC.box, turns: SRC.turns, symmetry: SRC.symmetry, loader: SRC.loader,
        signatures: SRC.signatures.slice(), flameAt: SRC.flameAt.slice(), baseAt: SRC.baseAt.slice(),
        spiritAt: SRC.spiritAt, spiritSize: SRC.spiritSize, wow: SRC.wow, cuts: CUTS.slice(), parts: PARTS.slice(),
        defs: defs,
        verify: function (src) { return verify(src || SRC); },
        has: function (cut) { return typeof SRC.cuts[cut] === 'function'; },
        motif: function () { return SRC.motif; },
        // a repeatable instance: a <use> of the cut's symbol
        static: function (cut, size, cls) {
            defs();
            var s = svgEl(size || 24, cls);
            var u = document.createElementNS(NS, 'use');
            u.setAttribute('href', '#mk-' + cutOf(cut));
            s.appendChild(u);
            return s;
        },
        staticHtml: function (cut, size, cls) {
            var k = 's|' + cut + '|' + size + '|' + (cls || '');
            if (!_html[k]) _html[k] = this.static(cut, size, cls).outerHTML;
            else defs();
            return _html[k];
        },
        // a live instance the moments can move: flames turn about data-at, the body about baseAt; its own clip id
        live: function (cut, size, cls) {
            var s = svgEl(size || 64, 'mk-live' + (cls ? ' ' + cls : ''));
            var uid = 'mk-clip-' + Math.random().toString(36).slice(2, 9);
            s.innerHTML = SRC.cuts[cutOf(cut)]().replace(/id="mk-clip"/g, 'id="' + uid + '"').replace(/url\(#mk-clip\)/g, 'url(#' + uid + ')');
            s.setAttribute('data-cut', cut);
            [].forEach.call(s.querySelectorAll('g.mk-flame'), function (f) {
                var at = (f.getAttribute('data-at') || '0 0').split(' ');
                f.style.transformOrigin = at[0] + 'px ' + at[1] + 'px';
                f.style.transformBox = 'view-box';
            });
            var b = s.querySelector('g.mk-body');
            if (b) { b.style.transformOrigin = SRC.baseAt[0] + 'px ' + SRC.baseAt[1] + 'px'; b.style.transformBox = 'view-box'; }
            return s;
        },
        // the word at em px (D78-2827): classes brite and side, no fills; the host's CSS paints it
        word: function (px) {
            var em = px || 19;
            var w = document.createElementNS(NS, 'svg');
            w.setAttribute('class', 'bs-word');
            w.setAttribute('viewBox', '0 0 223.58 44.505');
            w.setAttribute('width', (3.5857 * em).toFixed(2));
            w.setAttribute('height', (0.7137 * em).toFixed(2));
            w.setAttribute('aria-hidden', 'true');
            w.setAttribute('focusable', 'false');
            w.innerHTML = WORD;
            return w;
        },
        wordHtml: function (px) { return this.word(px).outerHTML; },
        // RS-2 (D81-01): the spark alone, an ornament; paint is a colour, or 'line' for the outline. The door's star (D78-2828).
        spark: function (size, paint) {
            if (!SRC.spark) return null;
            var s = document.createElementNS(NS, 'svg');
            s.setAttribute('viewBox', '-3 -.5 30 30');   // the star fills the box the old star filled, so a host keeps its look
            s.setAttribute('width', String(size || 24));
            s.setAttribute('height', String(size || 24));
            s.setAttribute('aria-hidden', 'true');
            s.setAttribute('focusable', 'false');
            s.setAttribute('class', 'bs-spark');
            var line = paint === 'line';
            s.innerHTML = '<path d="' + SRC.spark.d + '"' + (line
                ? ' fill="none" stroke="currentColor" stroke-width="2.75" stroke-linecap="round" stroke-linejoin="round"'
                : ' fill="' + (paint || SRC.spark.fill) + '"') + '></path>';
            return s;
        },
        sparkHtml: function (size, paint) {
            var k = 'k|' + size + '|' + (paint || '');
            if (_html[k] === undefined) { var s = this.spark(size, paint); _html[k] = s ? s.outerHTML : ''; }
            return _html[k];
        },
        // the lockup: a.tb-logo to the feed; fillLockup holds the sizes
        lockup: function (cls) {
            var a = document.createElement('a');
            a.className = 'tb-logo' + (cls ? ' ' + cls : '');
            a.href = '#feed';
            a.setAttribute('aria-label', 'BriteSide, back to the feed');
            fillLockup(a);
            return a;
        },
        lockupHtml: function (cls) { return this.lockup(cls).outerHTML; },
        // BriteSide's own avatar: the flat cut in its context's avatar class (post-avatar unless given); inner rides inside.
        selfAvatar: function (px, cls, inner) {
            var s = document.createElement('span');
            s.className = (cls || 'post-avatar') + ' system mk-av';
            s.style.width = s.style.height = px + 'px';
            s.appendChild(this.static('flat', px));
            if (inner) s.insertAdjacentHTML('beforeend', inner);
            return s;
        },
        selfAvatarHtml: function (px, cls, inner) {
            var k = 'a|' + px + '|' + (cls || '');
            if (!_html[k]) _html[k] = this.selfAvatar(px, cls).outerHTML;
            else defs();
            return inner ? _html[k].replace(/<\/span>$/, function () { return inner + '</span>'; }) : _html[k];
        },
        // the spirit's seat: its PNG at spiritAt in a live copy, if the source has one
        seat: function (live, href) {
            var g = live && live.querySelector('g.mk-spirit');
            if (!g || !SRC.spiritAt || !(SRC.spiritSize > 0)) return null;
            var im = document.createElementNS(NS, 'image');
            im.setAttribute('href', href);
            im.setAttribute('width', String(SRC.spiritSize));
            im.setAttribute('x', String(SRC.spiritAt[0] - SRC.spiritSize / 2));
            im.setAttribute('y', String(SRC.spiritAt[1] - SRC.spiritSize));
            g.appendChild(im);
            return g;
        },
        // one cut as a standalone SVG, its picture inside
        svgFile: function (cut) {
            return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="' + SRC.box + '">' + SRC.cuts[cutOf(cut)]() + '</svg>\n';
        },
        // the host scan: [data-mark="cut:size"] gets a static instance, [data-lockup] the lockup (an <a> is filled,
        // any other replaced). Runs on DOMContentLoaded; renderers may call it.
        mount: function (root) {
            root = root || document;
            [].forEach.call(root.querySelectorAll('[data-mark]'), function (h) {
                if (h.firstElementChild) return;
                var p = String(h.getAttribute('data-mark')).split(':');
                h.appendChild(bsMark.static(p[0], +p[1] || 24));
            });
            // RS-2: [data-spark="size:paint"] gets the mark's spark (paint: a colour, or line)
            [].forEach.call(root.querySelectorAll('[data-spark]'), function (h) {
                if (h.firstElementChild) return;
                var p = String(h.getAttribute('data-spark')).split(':');
                var s = bsMark.spark(+p[0] || 24, p[1] || '');
                if (s) h.appendChild(s);
            });
            [].forEach.call(root.querySelectorAll('[data-lockup]'), function (h) {
                if (h.tagName === 'A') {
                    if (h.firstElementChild) return;
                    if (!h.getAttribute('href')) h.setAttribute('href', '#feed');
                    if (!h.getAttribute('aria-label')) h.setAttribute('aria-label', 'BriteSide, back to the feed');
                    h.classList.add('tb-logo');
                    fillLockup(h);
                } else {
                    h.parentNode.replaceChild(bsMark.lockup(h.className), h);
                }
            });
        }
    };
    // D78-2829: every size from BAR_HOUSE (D70-01's sizes were the old mark's)
    function fillLockup(a) {
        a.style.gap = bar(8, 28) + 'px';
        a.appendChild(bsMark.static('icon', bar(1536, 1448)));
        a.appendChild(bsMark.word(bar(19, 28)));
    }

    window.bsMark = bsMark;
    defs();
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { bsMark.mount(); });
    else bsMark.mount();
})();
