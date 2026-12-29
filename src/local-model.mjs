import {answerQuestion} from '../server/answer.mjs?v=20261229-query-rewrite';

const runtime = 'https://cdn.jsdelivr.net/npm/@mlc-ai/web-llm@0.2.87/+esm';
const models = {
  compact: 'Qwen2.5-1.5B-Instruct-q4f32_1-MLC',
  expanded: 'Qwen2.5-3B-Instruct-q4f32_1-MLC'
};
let activeModel;
let enginePromise;
let queue = Promise.resolve();

export async function localModelSupport(gpu = globalThis.navigator?.gpu) {
  try { return Boolean(await gpu?.requestAdapter()); }
  catch { return false; }
}

async function loadEngine(modelId, onProgress) {
  const {CreateWebWorkerMLCEngine} = await import(runtime);
  const worker = new Worker(new URL('./local-model-worker.mjs', import.meta.url), {type: 'module'});
  try {
    const engine = await Promise.race([
      CreateWebWorkerMLCEngine(worker, modelId, {
        initProgressCallback: report => onProgress(Math.round(report.progress * 100))
      }),
      new Promise((_, reject) => worker.addEventListener('error', reject, {once: true}))
    ]);
    return {engine, worker};
  } catch (error) {
    worker.terminate();
    throw error;
  }
}

export function createLocalCompletion(engine, signal) {
  return async (instructions, input, schema) => {
    signal?.throwIfAborted();
    const result = await engine.chat.completions.create({
      messages: [{role: 'system', content: instructions}, {role: 'user', content: JSON.stringify(input)}],
      temperature: 0,
      max_tokens: 650,
      response_format: {type: 'json_object', schema: JSON.stringify(schema)}
    });
    signal?.throwIfAborted();
    const choice = result.choices?.[0];
    if (!choice?.message?.content || choice.finish_reason === 'length') throw new Error('Incomplete local response');
    return JSON.parse(choice.message.content);
  };
}

export function answerLocally(entries, question, mode, {signal, onProgress, onReady, model = 'compact'} = {}) {
  const task = queue.then(async () => {
    signal?.throwIfAborted();
    let complete;
    return answerQuestion(entries, question, mode, async (...args) => {
      signal?.throwIfAborted();
      if (!complete) {
        const modelId = models[model] || models.compact;
        if (enginePromise && activeModel !== modelId) {
          const previous = await enginePromise;
          previous.worker.terminate();
          enginePromise = undefined;
        }
        activeModel = modelId;
        enginePromise ??= loadEngine(modelId, onProgress || (() => {})).catch(error => {
          enginePromise = undefined;
          throw error;
        });
        const {engine} = await enginePromise;
        signal?.throwIfAborted();
        onReady?.();
        complete = createLocalCompletion(engine, signal);
      }
      return complete(...args);
    }, {evidenceBudget: 4300});
  });
  queue = task.catch(() => {});
  return task;
}
