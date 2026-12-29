import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {answerQuestion, openAIResponse} from './answer.mjs';

const {OPENAI_API_KEY, OPENAI_MODEL, PORT = '8787', HOST = '127.0.0.1'} = process.env;
const root = new URL('../', import.meta.url);
const files = new Map([
  ['/', ['index.html', 'text/html; charset=utf-8']],
  ['/src/answer-engine-validated.js', ['src/answer-engine-validated.js', 'text/javascript; charset=utf-8']],
  ['/src/local-model.mjs', ['src/local-model.mjs', 'text/javascript; charset=utf-8']],
  ['/src/local-model-worker.mjs', ['src/local-model-worker.mjs', 'text/javascript; charset=utf-8']],
  ['/server/answer.mjs', ['server/answer.mjs', 'text/javascript; charset=utf-8']],
  ['/src/answer-engine.js', ['src/answer-engine.js', 'text/javascript; charset=utf-8']],
  ['/data/public-metrics.json', ['data/public-metrics.json', 'application/json']],
  ['/data/public-search-index.json', ['data/public-search-index.json', 'application/json']]
]);
const complete = OPENAI_API_KEY && OPENAI_MODEL ? openAIResponse({apiKey: OPENAI_API_KEY, model: OPENAI_MODEL}) : null;
let index;
let nextRefresh = 0;
let inFlight = 0;
let usageDay = '';
let used = 0;

async function getIndex() {
  if (Date.now() >= nextRefresh) {
    const latest = JSON.parse(await readFile(new URL('data/public-search-index.json', root), 'utf8'));
    if (!Array.isArray(latest.entries)) throw new Error('Invalid search index');
    index = latest.entries;
    nextRefresh = Date.now() + 60000;
  }
  return index;
}

function send(res, status, body) {
  res.writeHead(status, {'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store'});
  res.end(JSON.stringify(body));
}

createServer(async (req, res) => {
  const route = (req.url || '/').split('?')[0];
  try {
    if (route === '/api/status' && req.method === 'GET') return send(res, 200, {enabled: Boolean(complete)});
    if (route === '/api/answer' && req.method === 'POST') {
      if (!complete) return send(res, 503, {error: 'model_unavailable'});
      if (req.headers['sec-fetch-site'] === 'cross-site') return send(res, 403, {error: 'cross_site'});
      if (req.headers['content-type']?.split(';')[0] !== 'application/json') return send(res, 415, {error: 'json_required'});
      let bytes = 0;
      const chunks = [];
      for await (const chunk of req.iterator({destroyOnReturn: false})) {
        bytes += chunk.length;
        if (bytes > 8192) {
          res.setHeader('Connection', 'close');
          return send(res, 413, {error: 'request_too_large'});
        }
        chunks.push(chunk);
      }
      let body;
      try { body = JSON.parse(Buffer.concat(chunks).toString('utf8')); }
      catch { return send(res, 400, {error: 'invalid_json'}); }
      const question = typeof body?.question === 'string' ? body.question.trim() : '';
      if (!question || question.length > 1200) return send(res, 400, {error: 'invalid_question'});
      const today = new Date().toISOString().slice(0, 10);
      if (today !== usageDay) { usageDay = today; used = 0; }
      if (inFlight >= 2 || used >= 100) return send(res, 429, {error: 'capacity_reached'});
      inFlight++;
      used++;
      try {
        const result = await answerQuestion(await getIndex(), question, body.mode === 'researcher' ? 'researcher' : 'regular', complete);
        return send(res, 200, result);
      } finally { inFlight--; }
    }
    const file = files.get(route);
    if (req.method !== 'GET' || !file) return send(res, 404, {error: 'not_found'});
    const [path, type] = file;
    const content = await readFile(new URL(path, root));
    res.writeHead(200, {'Content-Type': type, 'X-Content-Type-Options': 'nosniff', 'Cache-Control': 'no-cache'});
    res.end(route === '/' && complete
      ? content.toString('utf8').replace('<head>', '<head><meta name="answer-service" content="enabled">')
      : content);
  } catch {
    if (!res.headersSent && !res.destroyed) send(res, 502, {error: 'answer_service_failed'});
  }
}).listen(Number(PORT), HOST, () => process.stdout.write('Answer service listening on ' + HOST + ':' + PORT + '\n'));
