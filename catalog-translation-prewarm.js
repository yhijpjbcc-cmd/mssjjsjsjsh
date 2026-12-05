'use strict';

// Compatibility adapter. Catalog pre-translation now runs through the durable
// translation service (translation-service.js): SQLite cache, retry queue and
// provider fallback. This module keeps the catalog-string collector and the old
// factory signature so existing callers/tests keep working.

const crypto = require('node:crypto');
const { keepTargetLanguageRuns, splitChunks, detectLanguage } = require('./translation-providers');

const ARABIC = /[\u0600-\u06FF]/;
const LATIN = /[A-Za-z]/;
const MAX_TEXT = 2400;

function languageOf(value) {
  return detectLanguage(value);
}

function cacheKey(target, text) {
  return crypto.createHash('sha256').update(target + '\n' + String(text).normalize('NFKC')).digest('hex');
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

// Legacy factory: requires the live translation service.
function createCatalogTranslationPrewarm(deps = {}) {
  const service = deps.service;
  if (!service || typeof service.backfill !== 'function') throw new Error('translation_service_required');
  return {
    run: (options = {}) => service.backfill(options),
    schedule: (delay) => service.schedule(delay),
    status: () => service.status(),
    service
  };
}

module.exports = { createCatalogTranslationPrewarm, collectCatalogStrings, languageOf, cacheKey, splitChunks, keepTargetLanguageRuns };
