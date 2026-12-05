'use strict';

// Orchestration layer: persistent cache + catalog translation + retry queue.
// The server wires this to its SQLite database and catalog readers; nothing in
// here talks to the database directly except through translation-store.js.

const fs = require('node:fs');
const path = require('node:path');
const providers = require('./translation-providers');
const { createTranslationStore, sourceHash, normalizeText } = require('./translation-store');

const SERVICE_FIELDS = ['name', 'description', 'details', 'categoryDescription'];
const CATEGORY_FIELDS = ['name', 'description'];
const TARGETS = ['ar', 'en'];
const MAX_QUEUE_ATTEMPTS = 20;

function serviceEntityId(row, key) {
  if (!row || typeof row !== 'object') return '';
  const provider = String(row.providerId || row.providerID || row.sourceProviderId || '').trim();
  const providerService = String(row.providerServiceId || row.smmpartyId || row.sourceServiceId || row.serviceId || '').trim();
  if (provider && providerService) return 'provider:' + provider + '|' + providerService;
  const site = String(row.siteServiceId || row.internalServiceId || row.sadaServiceId || '').trim();
  if (site) return 'site:' + site;
  if (key) return 'row:' + String(key);
  return '';
}

function categoryEntityId(key) {
  return key ? 'category:' + String(key) : '';
}

function serviceFieldSource(row, field) {
  if (!row || typeof row !== 'object') return '';
  if (field === 'name') return String(row.name || row.providerServiceName || '').trim();
  if (field === 'description') {
    if (row.descriptionSource === 'manual' || row.manualDescriptionSource === 'admin' || row.descriptionManuallySet === true) return '';
    return String(row.description || row.desc || '').trim();
  }
  if (field === 'details') return String(row.details || row.providerDetails || '').trim();
  if (field === 'categoryDescription') return String(row.categoryDescription || row.providerCategoryDescription || '').trim();
  return '';
}

function categoryFieldSource(meta, field) {
  if (!meta || typeof meta !== 'object') return '';
  if (field === 'name') return String(meta.name || '').trim();
  if (field === 'description') return String(meta.description || meta.categoryDescription || meta.providerCategoryDescription || '').trim();
  return '';
}

function outputFieldName(field, target) {
  return field + (target === 'ar' ? 'Arabic' : 'English');
}

function createTranslationService(options = {}) {
  const env = options.env || process.env;
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  const now = typeof options.now === 'function' ? options.now : () => new Date().toISOString();
  const logger = options.logger || console;
  const readServices = typeof options.readServices === 'function' ? options.readServices : () => ({});
  const readCategoryMeta = typeof options.readCategoryMeta === 'function' ? options.readCategoryMeta : () => ({});
  const backupDir = options.backupDir || '';
  const autostart = String(env.SADA_TRANSLATION_AUTOSTART || '1') !== '0';

  const store = createTranslationStore({
    getDb: options.getDb,
    readJSON: options.readJSON,
    now,
    logger,
    textLimit: options.textLimit
  });

  let running = false;
  let queueTimer = null;
  let backfillTimer = null;
  let lastBackfill = null;
  let lastQueueRun = null;
  let lastError = '';
  let backupPath = '';

  function configured() {
    return providers.providerOrder(env).filter(name => providers.providerAvailable(name, env));
  }

  // ---- one-time backup before the first database write --------------------
  function ensureBackup() {
    if (backupPath) return backupPath;
    try {
      const saved = store.meta('translationBackupPath');
      if (saved) { backupPath = saved; return backupPath; }
      if (!backupDir) return '';
      const stamp = new Date().toISOString().replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
      const target = path.join(backupDir, 'translation-pre-migration-' + stamp + '.sqlite');
      fs.mkdirSync(backupDir, { recursive: true, mode: 0o700 });
      store.backupTo(target);
      backupPath = target;
      store.setMeta('translationBackupPath', target);
      store.setMeta('translationBackupAt', now());
      logger.info?.('[TRANSLATION_DB_BACKUP_OK]', path.basename(target));
      return target;
    } catch (error) {
      lastError = String(error?.message || error);
      logger.warn?.('[TRANSLATION_DB_BACKUP_SKIPPED]', lastError.slice(0, 180));
      return '';
    }
  }

  // ---- core translation with cache ---------------------------------------
  function sourceLanguageHint(text) {
    const detected = providers.detectLanguage(text);
    if (detected) return detected;
    return /[A-Za-z\u0600-\u06FF]/.test(text) ? '' : 'auto';
  }

  async function translateForTarget(text, target, opts = {}) {
    const source = String(text || '').trim();
    if (!source) return { text: '', provider: 'none', native: false, cached: false };
    const cached = store.textGet(target, source);
    if (cached && cached.translated) return { text: cached.translated, provider: cached.provider || 'cache', native: false, cached: true };
    const detected = providers.detectLanguage(source);
    if (detected === target) return { text: source, provider: 'native', native: true, cached: false };
    const languageParts = providers.keepTargetLanguageRuns(source, target);
    if (!languageParts.some(part => part.translate)) return { text: source, provider: 'native', native: true, cached: false };
    const produced = [];
    const usedProviders = new Set();
    let segmented = false;
    for (const part of languageParts) {
      if (!part.translate) { produced.push(part.text); continue; }
      for (const chunk of providers.splitChunks(part.text, 1600)) {
        if (!chunk.trim()) { produced.push(chunk); continue; }
        const hint = providers.detectLanguage(chunk) || sourceLanguageHint(chunk) || 'auto';
        const key = store.segmentKey(target, hint, chunk);
        const cachedPart = store.getByKey(key);
        if (cachedPart && cachedPart.translated) { produced.push(cachedPart.translated); usedProviders.add(cachedPart.provider || 'cache'); segmented = true; continue; }
        const result = await providers.translateTextSegment(chunk, hint, target, { env, fetchImpl, timeoutMs: opts.timeoutMs });
        store.putByKey(key, { target, source: chunk, sourceLanguage: hint, translated: result.text, provider: result.provider, origin: 'segment' });
        produced.push(result.text);
        usedProviders.add(result.provider);
        segmented = true;
      }
    }
    const translated = produced.join('').replace(/\s+([،؛,.!?؟])/g, '$1').trim();
    if (!translated) throw new Error('translation_empty');
    const provider = segmented ? [...usedProviders].pop() || 'provider' : 'native';
    store.textPut({ target, source, sourceLanguage: detected || '', translated, provider, origin: 'full-text' });
    return { text: translated, provider, native: false, cached: false };
  }

  // ---- entity fields ------------------------------------------------------
  function missingTargets(entityType, entityId, field, text) {
    const hash = sourceHash(text);
    const missing = [];
    for (const target of TARGETS) {
      const existing = store.catalogGet(entityType, entityId, field, target);
      if (!existing || existing.sourceHash !== hash || !existing.translated) missing.push(target);
    }
    return missing;
  }

  function taskFor(entityType, entityId, field, source) {
    const text = normalizeText(source);
    if (!text || !entityId) return null;
    const missing = missingTargets(entityType, entityId, field, text);
    if (!missing.length) return null;
    return { entityType, entityId, field, source: text, targets: missing };
  }

  async function processTask(task, opts = {}) {
    const result = { entityType: task.entityType, entityId: task.entityId, field: task.field, translated: 0, pending: 0, providers: new Set() };
    for (const target of task.targets) {
      try {
        const translated = await translateForTarget(task.source, target, opts);
        if (!translated.text) { result.pending++; continue; }
        store.catalogPut({
          entityType: task.entityType, entityId: task.entityId, field: task.field, target,
          source: task.source, translated: translated.text,
          provider: translated.provider, status: translated.native ? 'native' : 'translated'
        });
        result.translated++;
        result.providers.add(translated.provider);
      } catch (error) {
        result.pending++;
        store.queuePut({ entityType: task.entityType, entityId: task.entityId, field: task.field, target, source: task.source, nextAt: Date.now() + 60000 });
        lastError = String(error?.message || error);
      }
    }
    return result;
  }

  async function runTasks(tasks, { budgetMs = 30000, concurrency = 3, limit = tasks.length, onProgress } = {}) {
    const list = tasks.slice(0, Math.max(1, limit));
    const deadline = Date.now() + Math.max(1000, budgetMs);
    let cursor = 0, translated = 0, pending = 0, processed = 0;
    const usedProviders = new Set();
    const worker = async () => {
      while (true) {
        if (Date.now() > deadline) return;
        const index = cursor++;
        if (index >= list.length) return;
        const result = await processTask(list[index]);
        processed++;
        translated += result.translated;
        pending += result.pending;
        for (const name of result.providers) usedProviders.add(name);
        onProgress?.(processed, list.length);
      }
    };
    await Promise.all(Array.from({ length: Math.min(Math.max(1, concurrency), list.length) }, () => worker()));
    return { processed, translated, pending, providers: [...usedProviders] };
  }

  // ---- catalog scan -------------------------------------------------------
  function collectTasks({ includeServices = true, includeCategories = true, limit = 5000, rotate = true } = {}) {
    const tasks = [];
    const seen = new Set();
    const add = (entityType, entityId, field, source) => {
      const key = entityType + '|' + entityId + '|' + field;
      if (!entityId || seen.has(key)) return;
      const task = taskFor(entityType, entityId, field, source);
      if (!task) return;
      seen.add(key);
      tasks.push(task);
    };
    let serviceCount = 0, categoryCount = 0;
    if (includeServices) {
      const services = readServices() || {};
      for (const [key, row] of Object.entries(services)) {
        if (!row || typeof row !== 'object' || row.deleted === true) continue;
        serviceCount++;
        if (serviceCount > limit) break;
        const entityId = serviceEntityId(row, key);
        if (!entityId) continue;
        for (const field of SERVICE_FIELDS) {
          const source = serviceFieldSource(row, field);
          if (source) add('service', entityId, field, source);
        }
      }
    }
    if (includeCategories) {
      const meta = readCategoryMeta() || {};
      for (const [key, row] of Object.entries(meta)) {
        if (!row || typeof row !== 'object') continue;
        categoryCount++;
        if (categoryCount > limit) break;
        const entityId = categoryEntityId(key);
        for (const field of CATEGORY_FIELDS) {
          const source = categoryFieldSource(row, field);
          if (source) add('category', entityId, field, source);
        }
      }
    }
    if (rotate && tasks.length > 1) {
      const cursor = Number(store.meta('backfillCursor', '0')) || 0;
      const offset = ((cursor % tasks.length) + tasks.length) % tasks.length;
      store.setMeta('backfillCursor', String((cursor + Math.min(tasks.length, 400)) % tasks.length));
      if (offset) tasks.push(...tasks.splice(0, offset));
    }
    return { tasks, serviceCount, categoryCount };
  }

  async function backfill(opts = {}) {
    if (running) return { ok: true, skipped: 'running', last: lastBackfill };
    running = true;
    const startedAt = Date.now();
    const budgetMs = Math.max(2000, Math.min(180000, Number(opts.budgetMs) || 45000));
    const limit = Math.max(1, Math.min(20000, Number(opts.limit) || 3000));
    const backup = ensureBackup();
    try {
      const { tasks, serviceCount, categoryCount } = collectTasks({ includeServices: opts.services !== false, includeCategories: opts.categories !== false, limit });
      const outcome = await runTasks(tasks, { budgetMs, concurrency: Number(env.SADA_TRANSLATION_CONCURRENCY) || 3, limit: opts.maxTasks || 600 });
      const remaining = Math.max(0, tasks.length - outcome.processed);
      lastBackfill = {
        at: now(), durationMs: Date.now() - startedAt, scannedServices: serviceCount, scannedCategories: categoryCount,
        tasks: tasks.length, processed: outcome.processed, translated: outcome.translated, pending: outcome.pending,
        remaining, providers: outcome.providers, backup
      };
      store.pruneTextCache();
      if (remaining > 0) scheduleBackfill(Math.min(5 * 60 * 1000, 15000 + remaining * 120));
      return { ok: true, ...lastBackfill, store: store.stats() };
    } catch (error) {
      lastError = String(error?.message || error);
      lastBackfill = { at: now(), durationMs: Date.now() - startedAt, error: lastError.slice(0, 240) };
      return { ok: false, error: lastError.slice(0, 240), store: store.stats() };
    } finally { running = false; }
  }

  // Translate the fields of rows that were just imported/saved. Budget bounded:
  // whatever does not finish is queued and retried in the background, so an
  // import never fails or loses a service because of translation.
  async function translateCatalogRows({ services = {}, serviceKeys = [], categoryMeta = {}, categoryKeys = [], budgetMs = 20000 } = {}) {
    const backup = ensureBackup();
    const tasks = [];
    const seen = new Set();
    const push = (entityType, entityId, field, source) => {
      const key = entityType + '|' + entityId + '|' + field;
      if (!entityId || seen.has(key)) return;
      const task = taskFor(entityType, entityId, field, source);
      if (!task) return;
      seen.add(key);
      tasks.push(task);
    };
    for (const key of serviceKeys) {
      const row = services[key];
      if (!row) continue;
      const entityId = serviceEntityId(row, key);
      for (const field of SERVICE_FIELDS) {
        const source = serviceFieldSource(row, field);
        if (source) push('service', entityId, field, source);
      }
    }
    for (const key of categoryKeys) {
      const row = categoryMeta[key];
      if (!row) continue;
      for (const field of CATEGORY_FIELDS) {
        const source = categoryFieldSource(row, field);
        if (source) push('category', categoryEntityId(key), field, source);
      }
    }
    const outcome = await runTasks(tasks, { budgetMs, concurrency: Number(env.SADA_TRANSLATION_CONCURRENCY) || 3, limit: tasks.length });
    return { ok: outcome.pending === 0, backup, tasks: tasks.length, translated: outcome.translated, pending: outcome.pending, providers: outcome.providers, deferred: Math.max(0, tasks.length - outcome.processed) };
  }

  // ---- retry queue --------------------------------------------------------
  async function processQueue({ limit = 30, budgetMs = 30000 } = {}) {
    const due = store.queueDue(limit, Date.now());
    if (!due.length) { lastQueueRun = { at: now(), processed: 0, translated: 0, pending: 0 }; return lastQueueRun; }
    const deadline = Date.now() + Math.max(1000, budgetMs);
    let translated = 0, pending = 0, processed = 0;
    for (const item of due) {
      if (Date.now() > deadline) break;
      processed++;
      if (Number(item.attempts || 0) >= MAX_QUEUE_ATTEMPTS) { store.queueDelete(item.key); continue; }
      try {
        const result = await translateForTarget(item.source, item.target, {});
        if (!result.text) throw new Error('translation_empty');
        store.catalogPut({ entityType: item.entityType, entityId: item.entityId, field: item.field, target: item.target, source: item.source, translated: result.text, provider: result.provider, status: result.native ? 'native' : 'translated' });
        store.queueDelete(item.key);
        translated++;
      } catch (error) {
        pending++;
        lastError = String(error?.message || error);
        store.queueFail(item.key, lastError);
      }
    }
    lastQueueRun = { at: now(), processed, translated, pending, remaining: store.stats().queued };
    return lastQueueRun;
  }

  // ---- read-time decoration ----------------------------------------------
  function decorateService(row, key) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) return row;
    const entityId = serviceEntityId(row, key);
    if (!entityId) return row;
    const fields = store.catalogEntity('service', entityId);
    if (!fields || !Object.keys(fields).length) return row;
    const out = { ...row };
    let complete = 0, total = 0, translatedAt = '';
    for (const field of SERVICE_FIELDS) {
      const source = serviceFieldSource(row, field);
      if (!source) continue;
      const hash = sourceHash(source);
      const records = fields[field] || {};
      for (const target of TARGETS) {
        total++;
        const entry = records[target];
        if (entry && entry.sourceHash === hash && entry.translated) {
          out[outputFieldName(field, target)] = entry.translated;
          complete++;
          if (entry.updatedAt > translatedAt) translatedAt = entry.updatedAt;
        }
      }
    }
    if (total) {
      out.translationStatus = complete === total ? 'complete' : (complete ? 'partial' : 'pending');
      if (translatedAt) out.translationUpdatedAt = translatedAt;
    }
    return out;
  }

  function decorateCategory(row, key) {
    if (!row || typeof row !== 'object' || Array.isArray(row)) return row;
    const entityId = categoryEntityId(key);
    if (!entityId) return row;
    const fields = store.catalogEntity('category', entityId);
    if (!fields || !Object.keys(fields).length) return row;
    const out = { ...row };
    let complete = 0, total = 0;
    for (const field of CATEGORY_FIELDS) {
      const source = categoryFieldSource(row, field);
      if (!source) continue;
      const hash = sourceHash(source);
      const records = fields[field] || {};
      for (const target of TARGETS) {
        total++;
        const entry = records[target];
        if (entry && entry.sourceHash === hash && entry.translated) {
          out[outputFieldName(field, target)] = entry.translated;
          complete++;
        }
      }
    }
    if (total) out.translationStatus = complete === total ? 'complete' : (complete ? 'partial' : 'pending');
    return out;
  }

  // ---- /api/translate/text contract --------------------------------------
  async function translateBatch(items, targetLanguage, opts = {}) {
    const target = providers.normalizeLanguage(targetLanguage);
    if (!TARGETS.includes(target)) throw new Error('invalid_target_language');
    const cacheOnly = opts.cacheOnly === true;
    const results = new Array(items.length);
    const pending = [];
    for (let index = 0; index < items.length; index++) {
      const item = items[index];
      const text = String(item.text || '').trim();
      const detected = providers.detectLanguage(text);
      const mixed = /[\u0600-\u06FF]/.test(text) && /[A-Za-z]/.test(text);
      if (detected === target && !mixed) { results[index] = { id: item.id, text, translated: text, status: 'already-target', cacheHit: false }; continue; }
      const cached = store.textGet(target, text);
      if (cached && cached.translated) { results[index] = { id: item.id, text, translated: cached.translated, status: 'cached', cacheHit: true }; continue; }
      if (cacheOnly) { results[index] = { id: item.id, text, translated: text, status: 'miss', cacheHit: false }; continue; }
      pending.push({ index, id: item.id, text, sourceLanguage: item.sourceLanguage });
    }
    let cursor = 0, translatedCount = 0, failedCount = 0;
    const usedProviders = new Set();
    const worker = async () => {
      while (cursor < pending.length) {
        const item = pending[cursor++];
        try {
          const translated = await translateForTarget(item.text, target, { timeoutMs: opts.timeoutMs });
          results[item.index] = { id: item.id, text: item.text, translated: translated.text, status: 'translated', cacheHit: false };
          translatedCount++;
          usedProviders.add(translated.provider);
        } catch (error) {
          results[item.index] = { id: item.id, text: item.text, translated: item.text, status: 'unavailable', cacheHit: false, error: String(error?.message || error).slice(0, 120) };
          failedCount++;
          lastError = String(error?.message || error);
        }
      }
    };
    const concurrency = Math.max(1, Math.min(4, Number(env.SADA_TRANSLATION_CONCURRENCY) || 2));
    await Promise.all(Array.from({ length: Math.min(concurrency, pending.length) }, () => worker()));
    return {
      targetLanguage: target,
      results,
      translatedCount,
      cacheHits: results.filter(row => row?.status === 'cached').length,
      untranslatedCount: failedCount,
      providers: [...usedProviders],
      availableProviders: availableProviders()
    };
  }

  function availableProviders() {
    const order = providers.providerOrder(env);
    return {
      offline: !!String(env.SADA_TRANSLATOR_URL || '').trim(),
      private: !!String(env.SADA_TRANSLATOR_URL || '').trim(),
      google: order.includes('google'),
      mymemory: order.includes('mymemory'),
      llm: !!String(env.SADA_TRANSLATION_LLM_KEY || '').trim() && !!String(env.SADA_TRANSLATION_LLM_URL || '').trim()
    };
  }

  function status() {
    return {
      running,
      autostart,
      configuredProviders: configured(),
      providers: providers.providerStatus(env),
      store: store.stats(),
      lastBackfill,
      lastQueueRun,
      lastError: lastError || null,
      backup: backupPath || store.meta('translationBackupPath')
    };
  }

  function coverage({ limit = 3000 } = {}) {
    const services = readServices() || {};
    const meta = readCategoryMeta() || {};
    let serviceTotal = 0, serviceComplete = 0, servicePartial = 0, serviceMissing = 0;
    let categoryTotal = 0, categoryComplete = 0, categoryMissing = 0;
    let scanned = 0;
    for (const [key, row] of Object.entries(services)) {
      if (!row || typeof row !== 'object' || row.deleted === true) continue;
      if (scanned++ >= limit) break;
      serviceTotal++;
      const decorated = decorateService(row, key);
      if (decorated.translationStatus === 'complete') serviceComplete++;
      else if (decorated.translationStatus === 'partial') servicePartial++;
      else serviceMissing++;
    }
    for (const [key, row] of Object.entries(meta)) {
      if (!row || typeof row !== 'object') continue;
      categoryTotal++;
      const decorated = decorateCategory(row, key);
      if (decorated.translationStatus === 'complete') categoryComplete++;
      else categoryMissing++;
    }
    return { services: { total: serviceTotal, complete: serviceComplete, partial: servicePartial, missing: serviceMissing }, categories: { total: categoryTotal, complete: categoryComplete, missing: categoryMissing } };
  }

  // ---- timers -------------------------------------------------------------
  function scheduleBackfill(delayMs = 15000) {
    if (!autostart) return;
    if (backfillTimer) clearTimeout(backfillTimer);
    backfillTimer = setTimeout(() => { backfillTimer = null; backfill().catch(() => {}); }, Math.max(500, delayMs));
    backfillTimer.unref?.();
  }

  function scheduleQueue(delayMs = 20000) {
    if (!autostart) return;
    if (queueTimer) clearTimeout(queueTimer);
    queueTimer = setTimeout(async () => {
      queueTimer = null;
      try { await processQueue(); } catch (error) { lastError = String(error?.message || error); }
      scheduleQueue(60000);
    }, Math.max(500, delayMs));
    queueTimer.unref?.();
  }

  function start({ backfillDelayMs = 15000, queueDelayMs = 8000 } = {}) {
    if (!autostart) return { started: false, reason: 'autostart-disabled' };
    scheduleQueue(queueDelayMs);
    scheduleBackfill(backfillDelayMs);
    return { started: true, backfillDelayMs, queueDelayMs, providers: configured() };
  }

  function stop() {
    if (queueTimer) clearTimeout(queueTimer);
    if (backfillTimer) clearTimeout(backfillTimer);
    queueTimer = null; backfillTimer = null;
  }

  return {
    store, start, stop, schedule: scheduleBackfill, scheduleQueue,
    translateForTarget, translateBatch, translateCatalogRows, backfill, processQueue,
    decorateService, decorateCategory, status, coverage, availableProviders,
    serviceEntityId, categoryEntityId, ensureBackup
  };
}

module.exports = { createTranslationService, serviceEntityId, categoryEntityId, SERVICE_FIELDS, CATEGORY_FIELDS };
