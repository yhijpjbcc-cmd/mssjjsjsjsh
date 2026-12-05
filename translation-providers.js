'use strict';

// Sada Iraq translation providers (network layer only, no storage).
// The persistent cache lives in SQLite (see translation-store.js). This module
// is deliberately stateless apart from a per-process circuit breaker, so it can
// be exercised by tests without touching the database.
//
// Provider order (env SADA_TRANSLATION_PROVIDERS, comma separated):
//   private  -> self-hosted Argos/Libre service via SADA_TRANSLATOR_URL
//   google   -> public Google web translation endpoint (no API key)
//   mymemory -> public MyMemory API (no API key; optional email for more quota)
//   llm      -> optional OpenAI-compatible endpoint, only when explicitly configured
// Every provider is optional; when none is usable the call fails with
// translation_not_configured instead of pretending success.

const ARABIC_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/;
const LATIN_RE = /[A-Za-z]/;
const ARABIC_LETTER_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/g;
const LATIN_LETTER_RE = /[A-Za-z]/g;

const GOOGLE_DEFAULT = 'https://translate.googleapis.com';
const GOOGLE_BATCH_DEFAULT = 'https://clients5.google.com';
const MYMEMORY_DEFAULT = 'https://api.mymemory.translated.net/get';

const DEFAULT_ORDER = ['private', 'google', 'mymemory'];
const PROVIDER_LABELS = {
  private: 'sada-private-offline',
  google: 'google-web-translate',
  mymemory: 'mymemory',
  llm: 'ai-llm'
};
const MAX_TEXT = 6000;
const MAX_BATCH = 40;

// Values that must survive translation byte-for-byte: URLs, e-mails, @mentions,
// code spans and every number (prices, quantities, IDs, 24/7 ...).
const PROTECTED_PATTERNS = [
  /```[\s\S]*?```/g,
  /`[^`\n]+`/g,
  /(?:https?:\/\/|www\.)[^\s<>"'`]+/gi,
  /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g,
  /@[A-Za-z0-9_]{2,}/g,
  /[$€£]?[+-]?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:[.,]\d+)?(?:\s?(?:%|‰|\$|€|£|USD|IQD|K\b|M\b|د\.ع|دينار|ريال))?/g
];

function envValue(env, key) {
  try { return String(env?.[key] ?? '').trim(); } catch { return ''; }
}

function normalizeLanguage(value) {
  const language = String(value || '').trim().toLowerCase();
  if (['ar', 'arabic', 'العربية', 'عربي'].includes(language)) return 'ar';
  if (['en', 'english', 'الإنجليزية', 'انجليزي'].includes(language)) return 'en';
  if (language === 'auto') return 'auto';
  return '';
}

function detectLanguage(value) {
  const text = String(value || '');
  const arabic = (text.match(ARABIC_LETTER_RE) || []).length;
  const latin = (text.match(LATIN_LETTER_RE) || []).length;
  if (!arabic && !latin) return '';
  if (arabic > latin) return 'ar';
  if (latin > arabic) return 'en';
  return '';
}

function targetScriptMissing(translated, source, target) {
  if (target === 'ar' && LATIN_RE.test(source) && !ARABIC_RE.test(translated)) return true;
  if (target === 'en' && ARABIC_RE.test(source) && !LATIN_RE.test(translated)) return true;
  return false;
}

function protectedTokens(text) {
  const source = String(text || '');
  const tokens = new Set();
  for (const pattern of PROTECTED_PATTERNS) {
    pattern.lastIndex = 0;
    for (const match of source.matchAll(pattern)) {
      const value = String(match[0] || '').trim();
      if (value) tokens.add(value);
    }
  }
  return [...tokens];
}

// Split a text into protected and translatable runs, keeping the exact order.
function splitProtectedSegments(text) {
  const source = String(text || '');
  const matches = [];
  for (const pattern of PROTECTED_PATTERNS) {
    pattern.lastIndex = 0;
    for (const match of source.matchAll(pattern)) {
      if (!match[0]) continue;
      matches.push([match.index, match.index + match[0].length]);
    }
  }
  matches.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const [start, end] of matches) {
    const last = merged[merged.length - 1];
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else merged.push([start, end]);
  }
  const parts = [];
  let cursor = 0;
  for (const [start, end] of merged) {
    if (start > cursor) parts.push({ text: source.slice(cursor, start), translate: true });
    parts.push({ text: source.slice(start, end), translate: false });
    cursor = end;
  }
  if (cursor < source.length) parts.push({ text: source.slice(cursor), translate: true });
  if (!parts.length) parts.push({ text: source, translate: true });
  return parts;
}

// Keep runs already written in the target language untouched (mixed AR/EN text).
function keepTargetLanguageRuns(text, targetLanguage) {
  const source = String(text || '');
  const keepPattern = targetLanguage === 'ar'
    ? /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\u064B-\u065F\u0670]+/gu
    : /[A-Za-z]+(?:['’][A-Za-z]+)*/gu;
  const oppositePattern = targetLanguage === 'ar' ? /[A-Za-z]/ : /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]/;
  const parts = [];
  let cursor = 0;
  for (const match of source.matchAll(keepPattern)) {
    if (match.index > cursor) {
      const gap = source.slice(cursor, match.index);
      parts.push({ text: gap, translate: oppositePattern.test(gap) });
    }
    parts.push({ text: match[0], translate: false });
    cursor = match.index + match[0].length;
  }
  if (cursor < source.length) {
    const gap = source.slice(cursor);
    parts.push({ text: gap, translate: oppositePattern.test(gap) });
  }
  if (!parts.length) return [{ text: source, translate: oppositePattern.test(source) }];
  return parts;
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

function translatorUrl(value) {
  const raw = String(value || '').trim();
  if (!raw) throw new Error('translation_engine_not_configured');
  let url;
  try { url = new URL(raw); } catch { throw new Error('translation_engine_url_invalid'); }
  if (!['http:', 'https:'].includes(url.protocol)) throw new Error('translation_engine_url_invalid');
  if (url.username || url.password || url.hash) throw new Error('translation_engine_url_invalid');
  if (!url.pathname || url.pathname === '/') url.pathname = '/translate';
  return url.href;
}

function providerOrder(env = process.env, override) {
  const requested = Array.isArray(override)
    ? override
    : envValue(env, 'SADA_TRANSLATION_PROVIDERS').split(/[,\s]+/).filter(Boolean);
  const order = requested.length ? requested : DEFAULT_ORDER.slice();
  return order.map(name => String(name).trim().toLowerCase()).filter(name => Object.prototype.hasOwnProperty.call(PROVIDER_LABELS, name));
}

function llmConfigured(env) {
  return !!(envValue(env, 'SADA_TRANSLATION_LLM_URL') && envValue(env, 'SADA_TRANSLATION_LLM_KEY'));
}

function providerAvailable(name, env) {
  if (name === 'private') return !!envValue(env, 'SADA_TRANSLATOR_URL');
  if (name === 'google') return true;
  if (name === 'mymemory') return true;
  if (name === 'llm') return llmConfigured(env);
  return false;
}

// ---- circuit breaker -------------------------------------------------------
// A failing provider cools down before it is tried again; the other providers keep working.
let COOLDOWN_BASE_MS = 30 * 1000;
const HEALTH = new Map();
function healthOf(name) {
  if (!HEALTH.has(name)) HEALTH.set(name, { failures: 0, cooldownUntil: 0, lastError: '', lastSuccessAt: null, calls: 0, failuresTotal: 0 });
  return HEALTH.get(name);
}
function coolingDown(name) {
  const health = healthOf(name);
  return health.cooldownUntil > Date.now();
}
function markSuccess(name) {
  const health = healthOf(name);
  health.failures = 0; health.cooldownUntil = 0; health.lastError = ''; health.lastSuccessAt = new Date().toISOString(); health.calls++;
}
function markFailure(name, error) {
  const health = healthOf(name);
  health.calls++; health.failures++; health.failuresTotal++;
  health.lastError = String(error?.message || error || 'failed').slice(0, 180);
  const base = error?.quotaLimited ? 10 * 60 * 1000 : Math.max(500, Number(COOLDOWN_BASE_MS) || 30 * 1000);
  const factor = Math.min(6, Math.max(1, health.failures));
  health.cooldownUntil = Date.now() + Math.min(60 * 60 * 1000, base * factor);
}
function resetHealth() { HEALTH.clear(); }
function providerStatus(env = process.env) {
  return providerOrder(env).map(name => {
    const health = healthOf(name);
    return {
      key: name, label: PROVIDER_LABELS[name], configured: providerAvailable(name, env),
      cooldownUntil: health.cooldownUntil ? new Date(health.cooldownUntil).toISOString() : null,
      coolingDown: coolingDown(name), failures: health.failures, failuresTotal: health.failuresTotal,
      calls: health.calls, lastError: health.lastError || null, lastSuccessAt: health.lastSuccessAt
    };
  });
}

// ---- HTTP helpers ----------------------------------------------------------
function quotaError(message) {
  const error = new Error(message || 'translation_quota_limited');
  error.quotaLimited = true;
  return error;
}

async function httpJson(url, init, timeoutMs, fetchImpl) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(3000, Math.min(60000, Number(timeoutMs) || 15000)));
  try {
    const response = await fetchImpl(url, { ...init, signal: controller.signal, redirect: 'error' });
    const text = await response.text();
    if (response.status === 429) throw quotaError('translation_http_429');
    if (!response.ok) {
      const error = new Error('translation_http_' + response.status);
      error.statusCode = response.status;
      if (response.status === 403 && /quota|limit/i.test(text)) error.quotaLimited = true;
      throw error;
    }
    try { return text ? JSON.parse(text) : {}; } catch { throw new Error('translation_invalid_json'); }
  } catch (error) {
    if (error?.name === 'AbortError') throw new Error('translation_timeout');
    throw error;
  } finally { clearTimeout(timer); }
}

async function httpText(url, init, timeoutMs, fetchImpl) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), Math.max(3000, Math.min(60000, Number(timeoutMs) || 15000)));
  try {
    const response = await fetchImpl(url, { ...init, signal: controller.signal, redirect: 'error' });
    const text = await response.text();
    if (response.status === 429) throw quotaError('translation_http_429');
    if (!response.ok) throw new Error('translation_http_' + response.status);
    return text;
  } catch (error) {
    if (error?.name === 'AbortError') throw new Error('translation_timeout');
    throw error;
  } finally { clearTimeout(timer); }
}

// ---- providers -------------------------------------------------------------
async function googleSingle(text, from, to, options) {
  const env = options.env || process.env;
  const base = envValue(env, 'SADA_GOOGLE_TRANSLATE_URL') || GOOGLE_DEFAULT;
  const source = from === 'auto' ? 'auto' : from;
  const url = base.replace(/\/+$/, '') + '/translate_a/single?client=gtx&dt=t&sl=' + encodeURIComponent(source) + '&tl=' + encodeURIComponent(to) + '&q=' + encodeURIComponent(text);
  const data = await httpJson(url, { method: 'GET', headers: { Accept: 'application/json' } }, options.timeoutMs, options.fetchImpl);
  const segments = Array.isArray(data?.[0]) ? data[0] : [];
  const translated = segments.map(segment => Array.isArray(segment) ? String(segment[0] || '') : '').join('').trim();
  if (!translated) throw new Error('google_empty_translation');
  return translated;
}

async function googleBatch(texts, from, to, options) {
  const env = options.env || process.env;
  const base = envValue(env, 'SADA_GOOGLE_BATCH_URL') || GOOGLE_BATCH_DEFAULT;
  const source = from === 'auto' ? 'en' : from;
  const url = base.replace(/\/+$/, '') + '/translate_a/t?client=dict-chrome-ex&sl=' + encodeURIComponent(source) + '&tl=' + encodeURIComponent(to);
  const body = texts.map(text => 'q=' + encodeURIComponent(text)).join('&');
  const data = await httpJson(url, { method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json' }, body }, options.timeoutMs, options.fetchImpl);
  if (!Array.isArray(data) || data.length !== texts.length) throw new Error('google_batch_mismatch');
  return data.map(row => Array.isArray(row) ? String(row[0] || '') : String(row || ''));
}

async function mymemorySingle(text, from, to, options) {
  if (!['ar', 'en'].includes(to)) throw new Error('mymemory_unsupported_pair');
  const source = ['ar', 'en'].includes(from) ? from : 'en';
  if (source === to) throw new Error('mymemory_same_language');
  const env = options.env || process.env;
  const base = envValue(env, 'SADA_MYMEMORY_URL') || MYMEMORY_DEFAULT;
  const url = new URL(base);
  url.searchParams.set('q', text);
  url.searchParams.set('langpair', source + '|' + to);
  const email = envValue(env, 'SADA_MYMEMORY_EMAIL');
  if (email) url.searchParams.set('de', email);
  const data = await httpJson(url.toString(), { method: 'GET', headers: { Accept: 'application/json' } }, options.timeoutMs, options.fetchImpl);
  const translated = String(data?.responseData?.translatedText || '').trim();
  if (/MYMEMORY WARNING|QUOTA|ALL AVAILABLE FREE/i.test(translated) || data?.quotaFinished === true) throw quotaError('mymemory_quota_exceeded');
  if (!translated) throw new Error('mymemory_empty_translation');
  return translated;
}

async function privateSingle(text, from, to, options) {
  const env = options.env || process.env;
  const endpoint = translatorUrl(env.SADA_TRANSLATOR_URL);
  const source = ['ar', 'en'].includes(from) ? from : 'en';
  const data = await httpJson(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ q: text, source, target: to })
  }, options.timeoutMs, options.fetchImpl);
  const translated = String(data?.translatedText || data?.translation || '').trim();
  if (!translated) throw new Error('offline_translation_empty');
  return translated;
}

async function llmSingle(text, from, to, options) {
  const env = options.env || process.env;
  const endpoint = envValue(env, 'SADA_TRANSLATION_LLM_URL');
  const key = envValue(env, 'SADA_TRANSLATION_LLM_KEY');
  if (!endpoint || !key) throw new Error('llm_not_configured');
  const model = envValue(env, 'SADA_TRANSLATION_LLM_MODEL') || 'gpt-4o-mini';
  const languageName = to === 'ar' ? 'Arabic' : 'English';
  const body = JSON.stringify({
    model,
    temperature: 0,
    messages: [
      { role: 'system', content: 'You are a professional translator. Translate the user text into ' + languageName + '. Keep every number, price, URL, e-mail, @mention, identifier and symbol exactly as written. Do not add explanations, quotes or notes. Return only the translation.' },
      { role: 'user', content: text }
    ]
  });
  const data = await httpJson(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json', Authorization: 'Bearer ' + key }, body }, options.timeoutMs, options.fetchImpl);
  const translated = String(data?.choices?.[0]?.message?.content || '').trim();
  if (!translated) throw new Error('llm_empty_translation');
  return translated;
}

async function providerCall(name, text, from, to, options) {
  if (name === 'google') return googleSingle(text, from, to, options);
  if (name === 'mymemory') return mymemorySingle(text, from, to, options);
  if (name === 'private') return privateSingle(text, from, to, options);
  if (name === 'llm') return llmSingle(text, from, to, options);
  throw new Error('unknown_translation_provider');
}

// Translate one text with one provider while protecting numbers/URLs/IDs.
async function translateWithProvider(name, text, from, to, options) {
  const tokens = protectedTokens(text);
  const whole = await providerCall(name, text, from, to, options);
  if (tokens.every(token => whole.includes(token))) return whole;
  const parts = splitProtectedSegments(text);
  const output = [];
  for (const part of parts) {
    if (!part.translate || !/[A-Za-z\u0600-\u06FF]/.test(part.text)) { output.push(part.text); continue; }
    // Keep the exact whitespace around each run so words never glue together
    // next to a protected number/price/link.
    const leading = part.text.match(/^\s*/)[0];
    const trailing = part.text.match(/\s*$/)[0];
    const core = part.text.slice(leading.length, part.text.length - trailing.length);
    const partLanguage = detectLanguage(core) || from;
    output.push(leading + (core ? await providerCall(name, core, partLanguage, to, options) : '') + trailing);
  }
  return output.join('').replace(/\s{2,}/g, ' ');
}

function validateTranslation(translated, source, target) {
  const clean = String(translated || '').replace(/[\u200B-\u200F\uFEFF]/g, '').trim();
  if (!clean) throw new Error('translation_empty');
  if (clean.length > Math.max(MAX_TEXT, String(source).length * 8)) throw new Error('translation_too_long');
  if (targetScriptMissing(clean, source, target)) throw new Error('translation_missing_target_script');
  return clean;
}

// ---- public API ------------------------------------------------------------
async function translateTextSegment(text, sourceLanguage, targetLanguage, options = {}) {
  const source = String(text || '').trim();
  const to = normalizeLanguage(targetLanguage);
  const from = normalizeLanguage(sourceLanguage) || detectLanguage(source) || 'auto';
  if (!source || source.length > MAX_TEXT || !['ar', 'en'].includes(to) || from === to) throw new Error('invalid_translation_request');
  const env = options.env || process.env;
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  if (typeof fetchImpl !== 'function') throw new Error('translation_fetch_unavailable');
  const order = providerOrder(env, options.providers);
  const configured = order.filter(name => providerAvailable(name, env));
  if (!configured.length) throw new Error('translation_not_configured');
  COOLDOWN_BASE_MS = Math.max(500, Number(env.SADA_TRANSLATION_COOLDOWN_MS) || 30 * 1000);
  const failures = [];
  for (const name of configured) {
    if (coolingDown(name)) { failures.push(name + ':cooling_down'); continue; }
    try {
      const translated = await translateWithProvider(name, source, from, to, { ...options, env, fetchImpl });
      const clean = validateTranslation(translated, source, to);
      markSuccess(name);
      return { text: clean, provider: PROVIDER_LABELS[name], providerKey: name };
    } catch (error) {
      markFailure(name, error);
      failures.push(name + ':' + String(error?.message || error).slice(0, 120));
    }
  }
  const error = new Error('translation_unavailable');
  error.attempts = failures;
  throw error;
}

// Batch entry point used by the catalog backfill and the importer. Google's
// batch endpoint is used when it is first in order; otherwise calls run with
// bounded concurrency. Each row resolves independently.
async function translateBatchSegments(texts, sourceLanguage, targetLanguage, options = {}) {
  const list = Array.isArray(texts) ? texts : [];
  const env = options.env || process.env;
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  const to = normalizeLanguage(targetLanguage);
  const results = new Array(list.length);
  const pending = [];
  for (let index = 0; index < list.length; index++) {
    const text = String(list[index] || '').trim();
    const from = normalizeLanguage(sourceLanguage) || detectLanguage(text) || 'auto';
    if (!text || text.length > MAX_TEXT || !['ar', 'en'].includes(to) || from === to) { results[index] = { ok: false, error: 'invalid_translation_request' }; continue; }
    pending.push({ index, text, from });
  }
  if (!pending.length) return results;
  const order = providerOrder(env, options.providers);
  const configured = order.filter(name => providerAvailable(name, env));
  if (!configured.length) { for (const item of pending) results[item.index] = { ok: false, error: 'translation_not_configured' }; return results; }
  const batchProvider = configured[0];
  if (batchProvider === 'google' && !coolingDown('google') && pending.length > 1) {
    const allShort = pending.every(item => item.text.length <= 900);
    if (allShort) {
      const groups = [];
      for (let offset = 0; offset < pending.length; offset += MAX_BATCH) groups.push(pending.slice(offset, offset + MAX_BATCH));
      let failed = false;
      for (const group of groups) {
        try {
          const translated = await googleBatch(group.map(item => item.text), group[0].from, to, { ...options, env, fetchImpl });
          group.forEach((item, position) => {
            try {
              const clean = validateTranslation(translated[position], item.text, to);
              results[item.index] = { ok: true, text: clean, provider: PROVIDER_LABELS.google, providerKey: 'google' };
            } catch (error) { results[item.index] = { ok: false, error: String(error.message || error) }; }
          });
          markSuccess('google');
        } catch (error) {
          markFailure('google', error);
          failed = true;
          break;
        }
      }
      if (!failed) return results;
      for (const item of pending) results[item.index] = undefined;
    }
  }
  const concurrency = Math.max(1, Math.min(6, Number(env.SADA_TRANSLATION_CONCURRENCY) || 3));
  let cursor = 0;
  const worker = async () => {
    while (cursor < pending.length) {
      const item = pending[cursor++];
      try {
        const translated = await translateTextSegment(item.text, item.from, to, { ...options, env, fetchImpl });
        results[item.index] = { ok: true, text: translated.text, provider: translated.provider, providerKey: translated.providerKey };
      } catch (error) {
        results[item.index] = { ok: false, error: String(error.message || error), attempts: error.attempts || [] };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, pending.length) }, () => worker()));
  for (let index = 0; index < results.length; index++) if (!results[index]) results[index] = { ok: false, error: 'translation_unavailable' };
  return results;
}

module.exports = {
  translateTextSegment, translateBatchSegments, keepTargetLanguageRuns, translatorUrl, splitChunks,
  providerStatus, providerOrder, detectLanguage, protectedTokens, splitProtectedSegments,
  providerAvailable, resetHealth, normalizeLanguage, validateTranslation,
  PROVIDER_LABELS, DEFAULT_ORDER, MAX_TEXT
};
