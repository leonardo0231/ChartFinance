import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { Indicator, PineTS } from 'pinets';
import { previewSource, scripts } from '../pine-sources.mjs';

const bars = Array.from({ length: 250 }, (_, index) => {
    const price = 2674 + 7 * Math.sin(index / 10);
    const openTime = 1700000100000 + index * 300000;
    return { openTime, closeTime: openTime + 300000, open: price - 0.2,
        high: price + 0.7, low: price - 0.6, close: price, volume: 200 };
});

function load(id) {
    const { file } = scripts.find(script => script.id === id);
    const source = readFileSync(new URL('../' + file, import.meta.url), 'utf8');
    return new Indicator(previewSource(id, source));
}

for (const id of ['smart-zones', 'sr-strategy']) {
    test(id + ' exposes every input and renders zones with changed settings', async () => {
        const script = load(id);
        assert.equal(script.getInputsMeta().length, 45);
        if (id === 'sr-strategy') {
            assert.equal(script.getDeclarationType(), 'strategy');
            assert.equal(script.prop.initial_capital, 10000);
        }
        script.input.showEMA = true;
        script.input.dashboardStyle = 'Professional';
        script.input.dashboardPosition = 'Bottom Left';
        const { plots } = await new PineTS(bars, 'XAUUSD', '5').run(script);
        assert.ok(Number.isFinite(plots['EMA Fast'].data.at(-1).value));
        assert.ok(plots.__boxes__.data.at(-1).value.length);
        const [dashboard] = plots.__tables__.data.at(-1).value;
        assert.equal(dashboard.position, 'bottom_left');
        assert.equal(dashboard.rows, 12);
    });
}

for (const id of ['smart-zones', 'sr-strategy']) test(id + ' replaces completed entries and levels with exit labels', async () => {
    const source = load(id).source
        .replace(/^longSignal = .*$/m, 'longSignal = barstate.isconfirmed and bar_index == 40')
        .replace(/^shortSignal = .*$/m, 'shortSignal = barstate.isconfirmed and bar_index == 42');
    const candles = bars.slice(0, 45).map(bar => ({ ...bar }));
    candles[41].high += 30;
    candles[43].high += 30;
    candles[43].low -= 30;
    const drawingsAt = async count => {
        const { plots } = await new PineTS(candles.slice(0, count), 'XAUUSD', '5').run(new Indicator(source));
        const drawings = key => plots[key].data.at(-1).value.filter(drawing => !drawing._deleted);
        return { plots, labels: drawings('__labels__'), lines: drawings('__lines__') };
    };
    const active = await drawingsAt(41);
    assert.ok(active.labels.some(label => label.x === 40 && label.text.startsWith('LONG\n')));
    assert.equal(active.lines.filter(line => line.x1 === 40 && line.x2 === 60).length, 2);

    const resolved = await drawingsAt(45);
    assert.ok(resolved.plots['Long Signal'].data[40].value);
    assert.ok(resolved.plots['Short Signal'].data[42].value);
    assert.ok(resolved.labels.some(label => label.x === 41 && label.text === 'Long TP'));
    assert.ok(resolved.labels.some(label => label.x === 43 && label.text === 'Short SL'));
    assert.ok(resolved.labels.every(label => !/^(LONG|SHORT)\n/.test(label.text)));
    assert.ok(resolved.lines.every(line => !(line.x1 === 40 && line.x2 === 60) && !(line.x1 === 42 && line.x2 === 62)));
});

test('LuxAlgo levels retain the original pivot offset and accept settings', async () => {
    const script = load('levels-with-breaks');
    assert.equal(script.getInputsMeta().length, 4);
    script.input.rightBars = 7;
    script.input.toggleBreaks = false;
    const { plots } = await new PineTS(bars, 'XAUUSD', '5').run(script);
    for (const name of ['Support', 'Resistance']) {
        assert.equal(plots[name].options.offset, -8);
        assert.ok(plots[name].data.some(point => Number.isFinite(point.value)));
    }
    for (const name of Object.keys(plots).filter(key => key.startsWith('Break'))) {
        assert.ok(plots[name].data.every(point => !point.value));
    }
});
