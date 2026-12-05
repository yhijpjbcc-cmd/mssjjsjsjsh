'use strict';

// Durable translation storage inside the project's single SQLite database.
// Four dedicated tables keep translations independent from the catalog JSON
// roots, so provider price updates or catalog refreshes can never delete them:
//   sada_translation_text         full-text + segment cache (keyed by content hash)
//   sada_catalog_translations     per service/category field, per target language
//   sada_translation_queue        failed/pending fields retried in the background
//   sada_translation_meta         migration markers and bookkeeping
// All writes are transactional; reads use prepared statements.

const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const SCHEMA_VERSION = '1';
const DEFAULT_TEXT_LIMIT = 200000;

function normalizeText(value) {
  return String(value ?? '').normalize('NFKC').replace(/\s+/g, ' ').trim();
}

function hashText(value) {
  return normalizeText(value).toLowerCase();
}

function textKey(target, text) {
  return crypto.createHash('sha256').update(String(target) + '\n' + hashText(text)).digest('hex');
}

function segmentKey(target, sourceLanguage, text) {
  return 'segment:' + crypto.createHash('sha256').update(String(target) + '\n' + String(sourceLanguage || '') + '\n' + hashText(text)).digest('hex');
}

function sourceHash(text) {
  return crypto.createHash('sha256').update(hashText(text)).digest('hex');
}

function safeId(value) {
  return String(value ?? '').trim().slice(0, 240);
}

function createTranslationStore(options = {}) {
  const getDb = typeof options.getDb === 'function' ? options.getDb : () => null;
  const readJSON = typeof options.readJSON === 'function' ? options.readJSON : () => ({});
  const now = typeof options.now === 'function' ? options.now : () => new Date().toISOString();
  const logger = options.logger || console;
  const textLimit = Math.max(1000, Number(options.textLimit) || DEFAULT_TEXT_LIMIT);

  let activeDb = null;
  let initialized = false;
  let statements = null;
  let catalogIndex = null;
  let entityIndex = null;
  let lastError = '';

  function rawDb() {
    const local = getDb();
    const raw = local && local._db ? local._db : null;
    if (!raw) return null;
    if (raw !== activeDb) {
      activeDb = raw;
      initialized = false;
      statements = null;
      catalogIndex = null;
      entityIndex = null;
    }
    if (!initialized) init(raw);
    return raw;
  }

  function init(db) {
    db.exec(`
      CREATE TABLE IF NOT EXISTS sada_translation_text (
        cache_key TEXT PRIMARY KEY,
        target TEXT NOT NULL,
        source TEXT NOT NULL,
        source_lang TEXT,
        translated TEXT NOT NULL,
        provider TEXT,
        origin TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        hits INTEGER NOT NULL DEFAULT 0
      );
      CREATE INDEX IF NOT EXISTS idx_sada_translation_text_target ON sada_translation_text(target);
      CREATE INDEX IF NOT EXISTS idx_sada_translation_text_updated ON sada_translation_text(updated_at);
      CREATE TABLE IF NOT EXISTS sada_catalog_translations (
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        field TEXT NOT NULL,
        target TEXT NOT NULL,
        source TEXT NOT NULL,
        source_hash TEXT NOT NULL,
        translated TEXT NOT NULL,
        provider TEXT,
        status TEXT NOT NULL DEFAULT 'translated',
        updated_at TEXT NOT NULL,
        PRIMARY KEY(entity_type, entity_id, field, target)
      ) WITHOUT ROWID;
      CREATE TABLE IF NOT EXISTS sada_translation_queue (
        item_key TEXT PRIMARY KEY,
        entity_type TEXT NOT NULL,
        entity_id TEXT NOT NULL,
        field TEXT NOT NULL,
        target TEXT NOT NULL,
        source TEXT NOT NULL,
        source_hash TEXT NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        next_at INTEGER NOT NULL DEFAULT 0,
        last_error TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      ) WITHOUT ROWID;
      CREATE INDEX IF NOT EXISTS idx_sada_translation_queue_due ON sada_translation_queue(next_at);
      CREATE TABLE IF NOT EXISTS sada_translation_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
      ) WITHOUT ROWID;
    `);
    statements = {
      textGet: db.prepare('SELECT * FROM sada_translation_text WHERE cache_key=?'),
      textPut: db.prepare(`INSERT INTO sada_translation_text(cache_key,target,source,source_lang,translated,provider,origin,created_at,updated_at,hits)
        VALUES(?,?,?,?,?,?,?,?,?,0)
        ON CONFLICT(cache_key) DO UPDATE SET translated=excluded.translated, provider=excluded.provider, source_lang=excluded.source_lang, updated_at=excluded.updated_at`),
      textTouch: db.prepare('UPDATE sada_translation_text SET hits=hits+1 WHERE cache_key=?'),
      textCount: db.prepare('SELECT COUNT(*) AS n FROM sada_translation_text'),
      textPrune: db.prepare('DELETE FROM sada_translation_text WHERE cache_key IN (SELECT cache_key FROM sada_translation_text ORDER BY updated_at ASC LIMIT ?)'),
      catalogGet: db.prepare('SELECT * FROM sada_catalog_translations WHERE entity_type=? AND entity_id=? AND field=? AND target=?'),
      catalogPut: db.prepare(`INSERT INTO sada_catalog_translations(entity_type,entity_id,field,target,source,source_hash,translated,provider,status,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(entity_type,entity_id,field,target) DO UPDATE SET source=excluded.source, source_hash=excluded.source_hash, translated=excluded.translated, provider=excluded.provider, status=excluded.status, updated_at=excluded.updated_at`),
      catalogAll: db.prepare('SELECT * FROM sada_catalog_translations'),
      catalogCount: db.prepare('SELECT COUNT(*) AS n FROM sada_catalog_translations'),
      queuePut: db.prepare(`INSERT INTO sada_translation_queue(item_key,entity_type,entity_id,field,target,source,source_hash,attempts,next_at,last_error,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,0,?,NULL,?,?)
        ON CONFLICT(item_key) DO UPDATE SET source=excluded.source, source_hash=excluded.source_hash, next_at=excluded.next_at, updated_at=excluded.updated_at`),
      queueDue: db.prepare('SELECT * FROM sada_translation_queue WHERE next_at<=? ORDER BY next_at ASC LIMIT ?'),
      queueGet: db.prepare('SELECT * FROM sada_translation_queue WHERE item_key=?'),
      queueDelete: db.prepare('DELETE FROM sada_translation_queue WHERE item_key=?'),
      queueFail: db.prepare('UPDATE sada_translation_queue SET attempts=attempts+1, next_at=?, last_error=?, updated_at=? WHERE item_key=?'),
      queueCount: db.prepare('SELECT COUNT(*) AS n FROM sada_translation_queue'),
      metaGet: db.prepare('SELECT value FROM sada_translation_meta WHERE key=?'),
      metaPut: db.prepare('INSERT INTO sada_translation_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value')
    };
    initialized = true;
    migrateLegacyCache(db);
    db.prepare('INSERT INTO sada_translation_meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value').run('schemaVersion', SCHEMA_VERSION);
  }

  // One-time import of the previous JSON translation root so upgrading never
  // throws away translations that were already paid for / produced.
  function migrateLegacyCache(db) {
    try {
      const marker = statements.metaGet.get('legacyTranslationsMigrated');
      if (marker && String(marker.value) === 'true') return;
      const legacy = readJSON('translations.json', {});
      const rows = legacy && typeof legacy === 'object' && !Array.isArray(legacy) ? Object.entries(legacy) : [];
      let imported = 0;
      if (rows.length) {
        db.exec('BEGIN IMMEDIATE');
        try {
          const at = now();
          for (const [, record] of rows) {
            if (!record || typeof record !== 'object') continue;
            const target = String(record.target || '').toLowerCase();
            const source = String(record.source || '').trim();
            const translated = String(record.translated || '').trim();
            if (!['ar', 'en'].includes(target) || !source || !translated) continue;
            statements.textPut.run(textKey(target, source), target, source, String(record.sourceLanguage || ''), translated, String(record.provider || 'legacy-cache'), 'legacy-json-migration', at, at);
            imported++;
          }
          db.exec('COMMIT');
        } catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
      }
      statements.metaPut.run('legacyTranslationsMigrated', 'true');
      statements.metaPut.run('legacyTranslationsImportedAt', now());
      if (imported) logger.info?.('[TRANSLATION_CACHE_MIGRATED]', imported + ' legacy translations imported into SQLite.');
    } catch (error) {
      lastError = String(error?.message || error);
      logger.warn?.('[TRANSLATION_CACHE_MIGRATION_SKIPPED]', lastError.slice(0, 180));
    }
  }

  function transaction(db, work) {
    db.exec('BEGIN IMMEDIATE');
    try { const result = work(); db.exec('COMMIT'); return result; }
    catch (error) { try { db.exec('ROLLBACK'); } catch {} throw error; }
  }

  function textGet(target, text) {
    const db = rawDb(); if (!db) return null;
    try {
      const row = statements.textGet.get(textKey(target, text));
      if (!row) return null;
      return { source: row.source, target: row.target, sourceLanguage: row.source_lang || '', translated: row.translated, provider: row.provider || '', updatedAt: row.updated_at };
    } catch (error) { lastError = String(error?.message || error); return null; }
  }

  function getByKey(key) {
    const db = rawDb(); if (!db) return null;
    try {
      const row = statements.textGet.get(String(key));
      if (!row) return null;
      return { source: row.source, target: row.target, sourceLanguage: row.source_lang || '', translated: row.translated, provider: row.provider || '', updatedAt: row.updated_at };
    } catch (error) { lastError = String(error?.message || error); return null; }
  }

  function putByKey(key, record) {
    const db = rawDb(); if (!db) return false;
    const translated = String(record.translated || '').trim();
    if (!String(key || '').trim() || !translated) return false;
    try {
      const at = now();
      statements.textPut.run(String(key), String(record.target || ''), String(record.source || ''), String(record.sourceLanguage || ''), translated, String(record.provider || ''), String(record.origin || 'segment'), at, at);
      return true;
    } catch (error) { lastError = String(error?.message || error); return false; }
  }

  function textTouch(target, text) {
    const db = rawDb(); if (!db) return;
    try { statements.textTouch.run(textKey(target, text)); } catch {}
  }

  function textPut(record) {
    const db = rawDb(); if (!db) return false;
    const target = String(record.target || '').toLowerCase();
    const source = String(record.source || '').trim();
    const translated = String(record.translated || '').trim();
    if (!['ar', 'en'].includes(target) || !source || !translated) return false;
    try {
      const at = now();
      statements.textPut.run(textKey(target, source), target, source, String(record.sourceLanguage || ''), translated, String(record.provider || ''), String(record.origin || 'runtime'), at, at);
      return true;
    } catch (error) { lastError = String(error?.message || error); return false; }
  }

  function textPutMany(records) {
    const db = rawDb(); if (!db || !Array.isArray(records) || !records.length) return 0;
    let saved = 0;
    try {
      transaction(db, () => {
        const at = now();
        for (const record of records) {
          const target = String(record.target || '').toLowerCase();
          const source = String(record.source || '').trim();
          const translated = String(record.translated || '').trim();
          if (!['ar', 'en'].includes(target) || !source || !translated) continue;
          statements.textPut.run(textKey(target, source), target, source, String(record.sourceLanguage || ''), translated, String(record.provider || ''), String(record.origin || 'runtime'), at, at);
          saved++;
        }
      });
    } catch (error) { lastError = String(error?.message || error); }
    return saved;
  }

  function pruneTextCache() {
    const db = rawDb(); if (!db) return 0;
    try {
      const count = Number(statements.textCount.get()?.n || 0);
      if (count <= textLimit) return 0;
      const remove = Math.min(count - textLimit, Math.max(500, Math.floor(textLimit / 10)));
      statements.textPrune.run(remove);
      return remove;
    } catch (error) { lastError = String(error?.message || error); return 0; }
  }

  function catalogMap() {
    const db = rawDb();
    if (!db) return new Map();
    if (catalogIndex) return catalogIndex;
    const index = new Map();
    const entities = new Map();
    try {
      for (const row of statements.catalogAll.all()) {
        const entry = {
          entityType: row.entity_type, entityId: row.entity_id, field: row.field, target: row.target,
          source: row.source, sourceHash: row.source_hash, translated: row.translated,
          provider: row.provider || '', status: row.status, updatedAt: row.updated_at
        };
        index.set(row.entity_type + '\u0000' + row.entity_id + '\u0000' + row.field + '\u0000' + row.target, entry);
        const entityKey = row.entity_type + '\u0000' + row.entity_id;
        if (!entities.has(entityKey)) entities.set(entityKey, {});
        const fields = entities.get(entityKey);
        if (!fields[row.field]) fields[row.field] = {};
        fields[row.field][row.target] = entry;
      }
    } catch (error) { lastError = String(error?.message || error); }
    catalogIndex = index;
    entityIndex = entities;
    return index;
  }

  function catalogGet(entityType, entityId, field, target) {
    const key = String(entityType) + '\u0000' + safeId(entityId) + '\u0000' + String(field) + '\u0000' + String(target);
    const entry = catalogMap().get(key);
    if (entry) return entry;
    const db = rawDb(); if (!db) return null;
    try {
      const row = statements.catalogGet.get(String(entityType), safeId(entityId), String(field), String(target));
      if (!row) return null;
      const record = { entityType: row.entity_type, entityId: row.entity_id, field: row.field, target: row.target, source: row.source, sourceHash: row.source_hash, translated: row.translated, provider: row.provider || '', status: row.status, updatedAt: row.updated_at };
      catalogMap().set(key, record);
      return record;
    } catch (error) { lastError = String(error?.message || error); return null; }
  }

  function catalogPut(record) {
    const db = rawDb(); if (!db) return false;
    const entityType = String(record.entityType || '').trim();
    const entityId = safeId(record.entityId);
    const field = String(record.field || '').trim();
    const target = String(record.target || '').toLowerCase();
    const source = String(record.source || '').trim();
    const translated = String(record.translated || '').trim();
    if (!entityType || !entityId || !field || !['ar', 'en'].includes(target) || !source || !translated) return false;
    try {
      const at = now();
      const hash = sourceHash(source);
      statements.catalogPut.run(entityType, entityId, field, target, source, hash, translated, String(record.provider || ''), String(record.status || 'translated'), at);
      const entry = { entityType, entityId, field, target, source, sourceHash: hash, translated, provider: String(record.provider || ''), status: String(record.status || 'translated'), updatedAt: at };
      catalogMap().set(entityType + '\u0000' + entityId + '\u0000' + field + '\u0000' + target, entry);
      const entityKey = entityType + '\u0000' + entityId;
      if (!entityIndex) entityIndex = new Map();
      if (!entityIndex.has(entityKey)) entityIndex.set(entityKey, {});
      const fields = entityIndex.get(entityKey);
      if (!fields[field]) fields[field] = {};
      fields[field][target] = entry;
      return true;
    } catch (error) { lastError = String(error?.message || error); return false; }
  }

  function catalogEntity(entityType, entityId) {
    catalogMap();
    const found = entityIndex?.get(String(entityType) + '\u0000' + safeId(entityId));
    return found || {};
  }

  function queuePut(record) {
    const db = rawDb(); if (!db) return false;
    const entityType = String(record.entityType || '').trim();
    const entityId = safeId(record.entityId);
    const field = String(record.field || '').trim();
    const target = String(record.target || '').toLowerCase();
    const source = String(record.source || '').trim();
    if (!entityType || !entityId || !field || !['ar', 'en'].includes(target) || !source) return false;
    try {
      const at = now();
      const itemKey = [entityType, entityId, field, target].join('|');
      statements.queuePut.run(itemKey, entityType, entityId, field, target, source, sourceHash(source), Number(record.nextAt || 0), at, at);
      return true;
    } catch (error) { lastError = String(error?.message || error); return false; }
  }

  function queueDue(limit = 40, at = Date.now()) {
    const db = rawDb(); if (!db) return [];
    try {
      return statements.queueDue.all(Number(at) || Date.now(), Math.max(1, Math.min(500, Number(limit) || 40))).map(row => ({
        key: row.item_key, entityType: row.entity_type, entityId: row.entity_id, field: row.field,
        target: row.target, source: row.source, sourceHash: row.source_hash,
        attempts: Number(row.attempts || 0), nextAt: Number(row.next_at || 0), lastError: row.last_error || '', createdAt: row.created_at
      }));
    } catch (error) { lastError = String(error?.message || error); return []; }
  }

  function queueDelete(itemKey) {
    const db = rawDb(); if (!db) return;
    try { statements.queueDelete.run(String(itemKey)); } catch {}
  }

  function queueFail(itemKey, error, delayMs = 60000) {
    const db = rawDb(); if (!db) return;
    try {
      const attempts = Number(statements.queueGet.get(String(itemKey))?.attempts || 0) + 1;
      const delay = Math.min(6 * 60 * 60 * 1000, Math.max(15000, Number(delayMs) || 60000) * Math.min(12, attempts));
      statements.queueFail.run(Date.now() + delay, String(error || '').slice(0, 300), now(), String(itemKey));
    } catch (failure) { lastError = String(failure?.message || failure); }
  }

  function stats() {
    const db = rawDb();
    if (!db) return { available: false, textEntries: 0, catalogEntries: 0, queued: 0, lastError };
    try {
      return { available: true, textEntries: Number(statements.textCount.get()?.n || 0), catalogEntries: Number(statements.catalogCount.get()?.n || 0), queued: Number(statements.queueCount.get()?.n || 0), lastError };
    } catch (error) { return { available: false, textEntries: 0, catalogEntries: 0, queued: 0, lastError: String(error?.message || error) }; }
  }

  function backupTo(targetPath) {
    const local = getDb();
    if (!local || typeof local.backupTo !== 'function') throw new Error('database_backup_unavailable');
    const target = path.resolve(String(targetPath || ''));
    fs.mkdirSync(path.dirname(target), { recursive: true, mode: 0o700 });
    return local.backupTo(target);
  }

  function meta(key, fallback = null) {
    const db = rawDb(); if (!db) return fallback;
    try { const row = statements.metaGet.get(String(key)); return row ? row.value : fallback; } catch { return fallback; }
  }

  function setMeta(key, value) {
    const db = rawDb(); if (!db) return false;
    try { statements.metaPut.run(String(key), String(value)); return true; } catch { return false; }
  }

  return {
    textGet, getByKey, putByKey, textTouch, textPut, textPutMany, pruneTextCache,
    catalogGet, catalogPut, catalogEntity, catalogStats: () => ({ entries: catalogMap().size }),
    queuePut, queueDue, queueDelete, queueFail, stats, backupTo, meta, setMeta,
    textKey, segmentKey, sourceHash, normalizeText
  };
}

module.exports = { createTranslationStore, textKey, segmentKey, sourceHash, normalizeText, DEFAULT_TEXT_LIMIT };
