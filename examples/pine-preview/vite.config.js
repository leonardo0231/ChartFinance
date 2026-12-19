import { execFile } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import { scripts, previewSource } from '../pine-sources.mjs';

const python = fileURLToPath(new URL('../../.venv/Scripts/python.exe', import.meta.url));
const marketScript = fileURLToPath(new URL('./market.py', import.meta.url));
const moduleId = 'virtual:preview-sources';

export default defineConfig({
    server: { host: '127.0.0.1', port: 18769, strictPort: true },
    preview: { host: '127.0.0.1', port: 18769, strictPort: true },
    plugins: [{
        name: 'pine-preview',
        resolveId(id) {
            if (id === moduleId) return '\0' + moduleId;
        },
        load(id) {
            if (id !== '\0' + moduleId) return;
            const compiled = scripts.map(({ id, file, title }) => {
                const path = fileURLToPath(new URL('../' + file, import.meta.url));
                this.addWatchFile(path);
                return { id, title, source: previewSource(id, readFileSync(path, 'utf8')) };
            });
            return 'export default ' + JSON.stringify(compiled);
        },
        configureServer(server) {
            server.middlewares.use('/preview-market', serveMarket);
        },
        configurePreviewServer(server) {
            server.middlewares.use('/preview-market', serveMarket);
        },
    }],
});

function serveMarket(request, response) {
    const send = (status, payload) => {
        response.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
        response.end(JSON.stringify(payload));
    };
    if (request.method !== 'GET' || request.headers['sec-fetch-site'] === 'cross-site') {
        send(403, { error: 'Open this feed from the local preview.' });
        return;
    }
    const query = new URL(request.url, 'http://127.0.0.1').searchParams;
    const source = query.get('source');
    const symbol = query.get('symbol');
    const timeframe = query.get('timeframe');
    const limit = Number(query.get('limit') ?? 800);
    if (!['fixture', 'mt5'].includes(source) || !/^[a-zA-Z0-9_.#-]{1,64}$/.test(symbol ?? '')
        || !/^\d{0,4}[A-Z]?$/.test(timeframe ?? '') || !timeframe
        || !Number.isInteger(limit) || limit < 1 || limit > 3000) {
        send(400, { error: 'Check the symbol, timeframe and history limit.' });
        return;
    }
    const args = [marketScript];
    for (const name of ['from', 'to']) {
        const value = query.get(name);
        if (value === null) continue;
        if (!/^\d{1,13}$/.test(value)) {
            send(400, { error: 'The requested date is invalid.' });
            return;
        }
        args.push('--' + name + '-ms', value);
    }
    // The symbol is a positional argument, even for a broker ticker starting with "-".
    args.push('--', source, symbol, timeframe, String(limit));
    execFile(python, args, { windowsHide: true, timeout: 8000, maxBuffer: 2_000_000 }, (error, stdout) => {
        if (error) {
            send(503, { error: 'The candle reader could not start or timed out. Check the project Python environment and try again.' });
            return;
        }
        try {
            const data = JSON.parse(stdout);
            send(data.error ? 422 : 200, data);
        } catch {
            send(502, { error: 'The candle reader returned an invalid response.' });
        }
    });
}
