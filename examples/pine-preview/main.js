import { DataUnavailableError, Vela } from '@luxalgo/vela';
import { PineWorkerEngine } from '@luxalgo/vela-pinets';
import scripts from 'virtual:preview-sources';
import { settingsFields } from './settings.js';
import './style.css';

const element = id => document.getElementById(id);
const market = element('market');
const settings = element('settings');
const scriptMenu = element('script');
const status = element('status');
const preferences = new Map();
let active;
let chart;
let engine;
let chartLoaded = false;
let marketSource;
let marketGeneration = 0;

for (const script of scripts) scriptMenu.add(new Option(script.title, script.id));
const initial = new URLSearchParams(location.search);
if (initial.get('source') === 'mt5') market.elements.feed.value = 'mt5';

function report(message, error = false) {
    status.textContent = message;
    status.classList.toggle('error', error);
}

function candleProvider(source, ticker, onError) {
    return {
        listSymbols() {
            return [{ ticker }];
        },
        async getBars(symbol, timeframe, { from, to, limit } = {}) {
            const query = new URLSearchParams({ source, symbol, timeframe, limit: Math.min(limit ?? 800, 3000) });
            if (from != null) query.set('from', Math.trunc(from));
            if (to != null) query.set('to', Math.trunc(to));
            try {
                const response = await fetch('/preview-market?' + query);
                const result = await response.json();
                if (response.status === 422 && result.error?.includes('does not provide timeframe')) {
                    throw new DataUnavailableError({ reason: 'timeframe', symbol, timeframe, message: result.error });
                }
                if (!response.ok) throw new Error(result.error);
                return result.bars;
            } catch (error) {
                onError(error.message);
                throw error;
            }
        },
        getSymbolInfo(ticker) {
            const tickerid = 'LOCAL:' + ticker;
            return { ticker, tickerid, main_tickerid: tickerid, timezone: 'Etc/UTC' };
        },
    };
}

function setControls(enabled) {
    element('apply').disabled = !enabled;
    element('reset').disabled = !enabled;
}

function renderSettings(handle) {
    const saved = preferences.get(handle.id);
    element('fields').replaceChildren(
        ...settingsFields(handle.inputs, 'inputs', saved?.inputs ?? {}),
        ...settingsFields(handle.id === 'sr-strategy' ? handle.props : [], 'props', saved?.props ?? {}),
    );
    setControls(true);
}

function showScript() {
    if (!chartLoaded) return;
    active?.remove();
    element('fields').replaceChildren();
    setControls(false);
    const script = scripts.find(item => item.id === scriptMenu.value);
    const handle = chart.addIndicator(script.source, { id: script.id, title: script.title, ...preferences.get(script.id) });
    active = handle;
    report('Calculating ' + script.title + '...');
    handle.on('ready', () => {
        if (active !== handle) return;
        if (!element('fields').childElementCount) renderSettings(handle);
        report(marketSource + ' | ' + script.title + ' | Closed candles');
    });
    handle.on('error', ({ error }) => {
        if (active === handle) {
            if (handle.inputs.length && !element('fields').childElementCount) renderSettings(handle);
            report(error.message, true);
        }
    });
}

async function showMarket() {
    const { feed, symbol, timeframe } = market.elements;
    const source = feed.value;
    const ticker = symbol.value.trim();
    if (!ticker) return;
    const generation = ++marketGeneration;
    active = undefined;
    chart?.destroy();
    engine?.terminate();
    chartLoaded = false;
    setControls(false);
    element('fields').replaceChildren();
    marketSource = feed.selectedOptions[0].text;
    report('Loading ' + ticker + ' candles...');
    let loadError;
    const next = new Vela(element('chart'), {
        symbol: 'LOCAL:' + ticker,
        timeframe: timeframe.value,
        bars: 800, live: false, theme: 'dark', height: '100%',
        drawings: false, volume: false, animations: false,
    });
    chart = next;
    engine = new PineWorkerEngine({ props: 'strategy' });
    next.registerEngine('pine', engine);
    let barCount = 0;
    next.on('load:end', ({ bars }) => { barCount = bars; });
    next.data.registerProvider('local', candleProvider(source, ticker, message => {
        if (generation !== marketGeneration) return;
        loadError = message;
        report(message, true);
    }));
    try {
        await next.ready();
        if (generation !== marketGeneration) return;
        if (!barCount) {
            report(loadError ?? 'No candles were returned. Check the symbol and feed.', true);
            return;
        }
        chartLoaded = true;
        showScript();
    } catch (error) {
        if (generation === marketGeneration) report(loadError ?? error.message, true);
    }
}

function applySettings(reset) {
    if (!active) return;
    const handle = active;
    const previous = preferences.get(handle.id) ?? {};
    const values = { inputs: {}, props: {} };
    for (const control of settings.querySelectorAll('[data-key]')) {
        const { kind, key, defaultValue } = control.dataset;
        const value = reset ? JSON.parse(defaultValue) : control.type === 'checkbox' ? control.checked :
            control.type === 'number' ? control.valueAsNumber : control.value.trim();
        values[kind][key] = value;
    }
    preferences.set(handle.id, values);
    for (const [kind, setter] of [['inputs', 'setInputs'], ['props', 'setProps']]) {
        const changes = Object.fromEntries(Object.entries(values[kind]).filter(([key, value]) => {
            const field = handle[kind].find(item => item.key === key);
            return !Object.is(previous[kind]?.[key] ?? field.defval, value);
        }));
        if (Object.keys(changes).length) handle[setter](changes);
    }
    if (reset) renderSettings(handle);
}

market.addEventListener('submit', event => {
    event.preventDefault();
    showMarket();
});
scriptMenu.addEventListener('change', showScript);
settings.addEventListener('submit', event => {
    event.preventDefault();
    applySettings(false);
});
element('reset').addEventListener('click', () => applySettings(true));
showMarket();
