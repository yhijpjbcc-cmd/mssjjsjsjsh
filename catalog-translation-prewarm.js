'use strict';
// Background pre-translation of the public catalog (service names, categories, descriptions).
// Every string is stored in the same SQLite-backed translation cache used by /api/translate/text,
// in BOTH directions, so a language switch on the website is served from cache instantly.
const crypto = require('node:crypto');

const ARABIC = /[\u0600-\u06FF]/;
const LATIN = /[A-Za-z]/;
const CACHE_LIMIT = 40000;
const MAX_TEXT = 2400;

function languageOf(value) {
  const text = String(value || '');
  const ar = (text.match(/[\u0600-\u06FF]/g) || []).length;
  const en = (text.match(/[A-Za-z]/g) || []).length;
  if (ar > en * 1.15 && ar > 0) return 'ar';
  if (en > ar * 1.15 && en > 0) return 'en';
  return '';
}

function cacheKey(target, text) {
  return crypto.createHash('sha256').update(target + '\n' + String(text).normalize('NFKC')).digest('hex');
}

function splitChunks(value, maxBytes = 430) {
  const words = String(value).match(/\S+\s*/gu) || [String(value)];
  const chunks = [];
  let current = '';
  for (const word of words) {
    if (Buffer.byteLength(current + word, 'utf8') <= maxBytes) { current += word; continue; }
    if (current) { chunks.push(current); current = ''; }
    if (Buffer.byteLength(word, 'utf8') <= maxBytes) { current = word; continue; }
    let part = '';
    for (const char of Array.from(word)) {
      if (Buffer.byteLength(part + char, 'utf8') > maxBytes) { if (part) chunks.push(part); part = char; }
      else part += char;
    }
    current = part;
  }
  if (current) chunks.push(current);
  return chunks;
}

function eligibleText(value) {
  const text = String(value || '').trim();
  if (text.length < 2 || text.length > MAX_TEXT) return '';
  if (/^\d+(?:[.,]\d+)?$/.test(text) || /^(?:https?:\/\/|www\.)/i.test(text)) return '';
  if (!ARABIC.test(text) && !LATIN.test(text)) return '';
  return text;
}

// rows: services object + categoryMeta object, already projected to public fields.
function collectCatalogStrings({ services = {}, categoryMeta = {} } = {}) {
  const out = new Set();
  const add = (value) => { const text = eligibleText(value); if (text) out.add(text); };
  const addMany = (value) => { if (Array.isArray(value)) value.forEach(add); else add(value); };
  for (const row of Object.values(services || {})) {
    if (!row || typeof row !== 'object') continue;
    if (row.deleted === true || row.hidden === true || row.isHidden === true || row.enabled === false || row.active === false) continue;
    for (const field of ['name', 'description', 'descriptionOverride', 'desc', 'details', 'categoryDescription', 'freeDescription', 'category', 'section', 'sectionName', 'speed', 'averageTime', 'quality']) add(row[field]);
    addMany(row.groups);
    addMany(row.categories);
  }
  for (const meta of Object.values(categoryMeta || {})) {
    if (!meta || typeof meta !== 'object') continue;
    for (const field of ['name', 'description', 'desc']) add(meta[field]);
  }
  return [...out];
}

function createCatalogTranslationPrewarm(deps) {
  const {
    readJSON, writeJSON, translateTextSegment, collect,
    env = process.env, fetchImpl = globalThis.fetch, now = () => new Date().toISOString(), logger = console
  } = deps;
  let running = false;
  let pausedUntil = 0;
  let timer = null;
  let last = { at: null, pending: 0, translated: 0, failed: 0, quotaLimited: false, providers: [] };

  const primaryProviderReady = () => !!((env.SADA_AZURE_TRANSLATOR_KEY && env.SADA_AZURE_TRANSLATOR_REGION) || env.SADA_GOOGLE_TRANSLATE_API_KEY);

  function plan(strings, cache) {
    const tasks = [];
    for (const text of strings) {
      const mixed = ARABIC.test(text) && LATIN.test(text);
      const detected = languageOf(text);
      for (const target of ['ar', 'en']) {
        const key = cacheKey(target, text);
        const cached = cache[key];
        if (cached && cached.source === text && cached.target === target && String(cached.translated || '').trim()) continue;
        if (detected === target && !mixed) continue;
        const sourceLang = mixed ? (target === 'ar' ? 'en' : 'ar') : (detected && detected !== target ? detected : (target === 'ar' ? 'en' : 'ar'));
        tasks.push({ text, target, sourceLang, key });
      }
    }
    return tasks;
  }

  function segmentCacheKey(target, sourceLanguage, text) {
    return 'segment:' + crypto.createHash('sha256').update(target + '\n' + sourceLanguage + '\n' + String(text).normalize('NFKC')).digest('hex');
  }

  async function translateOne(task, providers, cache, produced) {
    const paragraphs = task.text.split(/\r?\n(?:\s*\r?\n)*/).map((v) => v.trim()).filter(Boolean);
    const translatedParagraphs = [];
    for (const paragraph of paragraphs) {
      const parts = [];
      for (const chunk of splitChunks(paragraph)) {
        const partKey = segmentCacheKey(task.target, task.sourceLang, chunk);
        const cachedPart = produced[partKey] || cache[partKey];
        if (cachedPart && cachedPart.source === chunk && cachedPart.target === task.target && String(cachedPart.translated || '').trim()) {
          providers.add('sqlite-segment-cache');
          parts.push(String(cachedPart.translated));
          continue;
        }
        const result = await translateTextSegment(chunk, task.sourceLang, task.target, { env, fetchImpl, timeoutMs: 10000 });
        providers.add(result.provider);
        produced[partKey] = { source: chunk, target: task.target, sourceLanguage: task.sourceLang, translated: result.text, provider: result.provider, updatedAt: now(), origin: 'prewarm-partial-segment' };
        parts.push(result.text);
      }
      translatedParagraphs.push(parts.join(' ').replace(/\s+([،؛,.!?؟])/g, '$1').trim());
    }
    const translated = translatedParagraphs.join('\n\n').trim();
    if (!translated) throw new Error('translation_empty');
    return translated;
  }

  async function run(options = {}) {
    if (running) return { ok: true, skipped: 'running' };
    if (!options.force && Date.now() < pausedUntil) return { ok: true, skipped: 'quota-pause', pausedUntil: new Date(pausedUntil).toISOString() };
    running = true;
    const providers = new Set();
    let translated = 0, failed = 0, quotaLimited = false, pending = 0;
    try {
      const strings = collect();
      const cacheRaw = readJSON('translations.json', {});
      const cache = cacheRaw && typeof cacheRaw === 'object' && !Array.isArray(cacheRaw) ? cacheRaw : {};
      const tasks = plan(strings, cache);
      pending = tasks.length;
      const budget = Math.max(1, Number(options.limit) || (primaryProviderReady() ? 400 : 40));
      const work = tasks.slice(0, budget);
      const produced = {};
      let next = 0;
      const worker = async () => {
        while (!quotaLimited) {
          const slot = next++;
          if (slot >= work.length) return;
          const task = work[slot];
          try {
            const text = await translateOne(task, providers, cache, produced);
            produced[task.key] = { source: task.text, target: task.target, translated: text, provider: [...providers].at(-1) || 'configured-provider', updatedAt: now(), origin: 'catalog-prewarm' };
            translated++;
          } catch (error) {
            failed++;
            if (error && error.quotaLimited === true) quotaLimited = true;
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(3, work.length) }, () => worker()));
      if (Object.keys(produced).length) {
        const latestRaw = readJSON('translations.json', {});
        const latest = latestRaw && typeof latestRaw === 'object' && !Array.isArray(latestRaw) ? latestRaw : {};
        Object.assign(latest, produced);
        const keys = Object.keys(latest);
        if (keys.length > CACHE_LIMIT) for (const key of keys.slice(0, keys.length - CACHE_LIMIT)) delete latest[key];
        writeJSON('translations.json', latest);
      }
      if (quotaLimited) pausedUntil = Date.now() + 2 * 60 * 60 * 1000;
      const remaining = Math.max(0, pending - translated);
      last = { at: now(), pending: remaining, translated, failed, quotaLimited, providers: [...providers] };
      if (remaining > 0 && !quotaLimited && translated > 0) schedule(60 * 1000);
      return { ok: true, ...last, totalStrings: strings.length };
    } catch (error) {
      logger.warn?.('[CATALOG_TRANSLATION_PREWARM_FAILED]', String(error?.message || error).slice(0, 160));
      return { ok: false, error: String(error?.message || error).slice(0, 160) };
    } finally {
      running = false;
    }
  }

  function schedule(delayMs = 6000) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => { timer = null; run().catch(() => {}); }, Math.max(500, delayMs));
    timer.unref?.();
  }

  return { run, schedule, status: () => ({ running, pausedUntil: pausedUntil ? new Date(pausedUntil).toISOString() : null, primaryProviderReady: primaryProviderReady(), last }) };
}

module.exports = { createCatalogTranslationPrewarm, collectCatalogStrings, languageOf, cacheKey, splitChunks };
