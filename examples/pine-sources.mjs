export const scripts = [
    { id: 'smart-zones', file: 'XAUUSD Pro v3.0 - Smart Zones.pine', title: 'XAUUSD Pro v3.0 - Smart Zones' },
    { id: 'sr-strategy', file: 'SR_strategy.pine', title: 'SR Strategy' },
    { id: 'levels-with-breaks', file: 'Support and Resistance Levels with Breaks.pine', title: 'Support and Resistance Levels with Breaks [LuxAlgo]' },
];

export function previewSource(id, source) {
    if (id === 'smart-zones') {
        // The later definitions also apply the configured volume filter.
        return source
            .replace(/^longSignal = barstate\.isconfirmed and bullishTouch[^\r\n]*\r?\n/m, '')
            .replace(/^shortSignal = barstate\.isconfirmed and bearishTouch[^\r\n]*\r?\n/m, '')
            .replace(/^(?:long|short)Signal := [^\r\n]*\r?\n/gm, '');
    }
    if (id === 'levels-with-breaks') {
        // PineTS starts at v5. Apply namespace and input syntax changes to the
        // runtime copy while keeping the pivot offsets and breakout rules.
        return source.replace('//@version = 4', '//@version=5')
            .replace(/\bstudy\(/g, 'indicator(')
            .replace(/\binput\(true\b/g, 'input.bool(true')
            .replace(/\binput\((\d+)/g, 'input.int($1')
            .replace(/\b(pivothigh|pivotlow|change|ema|crossunder|crossover)\(/g, 'ta.$1(')
            .replace(/ta\.change\((\w+)\) \?/g, 'ta.change($1) != 0 ?')
            .replace(/,\s*transp\s*=\s*0/g, '');
    }
    return source;
}
