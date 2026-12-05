'use strict';

// Restore a plain Sada Iraq Telegram ZIP backup into the persistent data directory.
// Legacy SADAENC1 ZIP.ENC archives remain supported when the original backup key is supplied.
// Usage: SADA_DATA_DIR=/data node restore-database-backup.js backup.zip [--replace]
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const zlib = require('node:zlib');
const { DatabaseSync } = require('node:sqlite');

function decryptArchive(input, secret) {
  const data = Buffer.isBuffer(input) ? input : fs.readFileSync(input);
  // The Telegram bot sends SADAENC1-wrapped encrypted ZIP files (.zip.enc).
  // Also accept a plain ZIP export from the same app after its normal manifest/SQLite checks.
  if (data.length >= 4 && data.readUInt32LE(0) === 0x04034b50) return Buffer.from(data);
  if (data.length < 36 || data.subarray(0, 8).toString('ascii') !== 'SADAENC1') throw new Error('صيغة النسخة غير صحيحة؛ ارفع ZIP أو النسخة المشفرة الصادرة من بوت صدى العراق.');
  if (String(secret || '').length < 24) throw new Error('مفتاح فك تشفير النسخة غير موجود أو غير صحيح. احفظ إعدادات بوت قاعدة البيانات نفسها التي أنشأت النسخة.');
  const key = crypto.scryptSync(String(secret), 'SadaIraq|database-backup|v1', 32);
  const iv = data.subarray(8, 20), tag = data.subarray(20, 36), ciphertext = data.subarray(36);
  const decipher = crypto.createDecipheriv('aes-256-gcm', key, iv);
  decipher.setAuthTag(tag);
  return Buffer.concat([decipher.update(ciphertext), decipher.final()]);
}
function crc32(buffer) {
  let crc = 0xFFFFFFFF;
  for (const byte of buffer) {
    crc ^= byte;
    for (let k = 0; k < 8; k++) crc = (crc & 1) ? (0xEDB88320 ^ (crc >>> 1)) : (crc >>> 1);
  }
  return (crc ^ 0xFFFFFFFF) >>> 0;
}
function unzipEntries(buffer) {
  let eocd = -1;
  for (let i = buffer.length - 22; i >= Math.max(0, buffer.length - 65557); i--) {
    if (buffer.readUInt32LE(i) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error('ملف ZIP الداخلي غير صالح.');
  const disk = buffer.readUInt16LE(eocd + 4), cdDisk = buffer.readUInt16LE(eocd + 6);
  const count = buffer.readUInt16LE(eocd + 10), cdSize = buffer.readUInt32LE(eocd + 12), cdOffset = buffer.readUInt32LE(eocd + 16);
  if (disk || cdDisk || count > 2000 || cdOffset + cdSize > eocd) throw new Error('نسخة ZIP متعددة الأقراص أو كبيرة/غير مدعومة.');
  const files = new Map(); const seenNames = new Set(); const skippedSensitiveFiles = []; let pos = cdOffset, total = 0;
  for (let i = 0; i < count; i++) {
    if (pos + 46 > buffer.length || buffer.readUInt32LE(pos) !== 0x02014b50) throw new Error('فهرس ZIP تالف.');
    const flags = buffer.readUInt16LE(pos + 8), method = buffer.readUInt16LE(pos + 10), crc = buffer.readUInt32LE(pos + 16);
    const compressedSize = buffer.readUInt32LE(pos + 20), size = buffer.readUInt32LE(pos + 24);
    const nameLen = buffer.readUInt16LE(pos + 28), extraLen = buffer.readUInt16LE(pos + 30), commentLen = buffer.readUInt16LE(pos + 32), offset = buffer.readUInt32LE(pos + 42);
    const nameEnd = pos + 46 + nameLen;
    if (nameEnd + extraLen + commentLen > buffer.length) throw new Error('اسم أو بيانات فهرس ZIP غير مكتملة.');
    const name = buffer.subarray(pos + 46, nameEnd).toString('utf8');
    pos = nameEnd + extraLen + commentLen;
    const normalized = name.replace(/\\/g, '/');
    if (!name || name.startsWith('/') || /^[A-Za-z]:/.test(name) || normalized.split('/').includes('..') || /[\u0000-\u001f]/.test(name)) throw new Error('النسخة تحتوي مسار ملف غير آمن.');
    if (name.endsWith('/')) continue;
    if (seenNames.has(normalized)) throw new Error('النسخة تحتوي ملفاً مكرراً: ' + normalized);
    seenNames.add(normalized);
    if ((flags & 1) || (flags & ~(0x0808)) || ![0, 8].includes(method) || size > 100 * 1024 * 1024) throw new Error('ملف داخلي مشفر بكلمة مرور أو يستخدم تنسيق ضغط غير مدعوم أو يتجاوز الحد المسموح.');
    const isSensitiveServerFile=/(?:^|\/)\.sada-(?:database-backup-key|session-secret|encryption-key)$/i.test(normalized) || /(?:^|\/)\.env(?:\.|$)/i.test(normalized) || /(?:^|\/)(?:id_rsa|id_ed25519|private-key(?:\.[^/]*)?|firebase-service-account\.json|firebase-connection\.json)$/i.test(normalized) || /\.(?:pem|p12|pfx)$/i.test(normalized);
    total += size; if (total > 300 * 1024 * 1024) throw new Error('الحجم الإجمالي بعد فك الضغط يتجاوز 300 ميغابايت.');
    if (offset + 30 > buffer.length || buffer.readUInt32LE(offset) !== 0x04034b50) throw new Error('رأس ملف ZIP الداخلي تالف.');
    const localFlags = buffer.readUInt16LE(offset + 6), localMethod = buffer.readUInt16LE(offset + 8);
    const localNameLen = buffer.readUInt16LE(offset + 26), localExtraLen = buffer.readUInt16LE(offset + 28);
    const localNameStart = offset + 30, localNameEnd = localNameStart + localNameLen;
    if (localNameEnd + localExtraLen > buffer.length) throw new Error('رأس اسم ملف ZIP الداخلي غير مكتمل.');
    const localName = buffer.subarray(localNameStart, localNameEnd).toString('utf8').replace(/\\/g, '/');
    if (localName !== normalized || localMethod !== method || localFlags !== flags || (localFlags & ~(0x0808))) throw new Error('اسم أو إعدادات الملف المحلي لا تطابق فهرس ZIP: ' + normalized);
    const dataStart = localNameEnd + localExtraLen, dataEnd = dataStart + compressedSize;
    if (dataEnd > cdOffset || dataEnd > buffer.length) throw new Error('بيانات ملف داخل ZIP غير مكتملة أو تتداخل مع الفهرس.');
    const compressed = buffer.subarray(dataStart, dataEnd);
    const out = method === 0 ? Buffer.from(compressed) : zlib.inflateRawSync(compressed, { maxOutputLength: 100 * 1024 * 1024 });
    if (out.length !== size || crc32(out) !== crc) throw new Error('تعذر التحقق من سلامة الملف: ' + normalized);
    if (isSensitiveServerFile) skippedSensitiveFiles.push(normalized);
    else files.set(normalized, out);
  }
  if (pos !== cdOffset + cdSize) throw new Error('حجم فهرس ZIP لا يطابق محتواه.');
  Object.defineProperty(files, 'skippedSensitiveFiles', { value: skippedSensitiveFiles.slice(), enumerable: false, configurable: false });
  return files;
}
function safeTarget(root, relative) {
  const normalized = String(relative || '').replace(/\\/g, '/');
  if (!normalized || normalized.startsWith('/') || /^[A-Za-z]:/.test(normalized) || normalized.split('/').some(x => !x || x === '.' || x === '..')) throw new Error('مسار استعادة غير صالح.');
  const target = path.resolve(root, ...normalized.split('/'));
  const rel = path.relative(root, target);
  if (rel.startsWith('..') || path.isAbsolute(rel)) throw new Error('مسار الاستعادة خارج مجلد البيانات.');
  return target;
}
function assertSafeFilesystemPath(root, target) {
  const relative = path.relative(root, target);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative)) throw new Error('مسار الاستعادة خارج مجلد البيانات.');
  let cursor = root;
  try { const rootStat = fs.lstatSync(root); if (rootStat.isSymbolicLink() || !rootStat.isDirectory()) throw new Error('مجلد البيانات غير آمن.'); }
  catch (error) { if (error.code !== 'ENOENT') throw error; }
  const parts = relative.split(path.sep);
  for (let i = 0; i < parts.length; i++) {
    cursor = path.join(cursor, parts[i]);
    try {
      const stat = fs.lstatSync(cursor);
      if (stat.isSymbolicLink()) throw new Error('تم رفض مسار استعادة يمر عبر رابط رمزي.');
      if (i < parts.length - 1 && !stat.isDirectory()) throw new Error('يوجد ملف يعترض مسار مجلد الاستعادة.');
      if (i === parts.length - 1 && !stat.isFile()) throw new Error('وجهة الاستعادة موجودة وليست ملفاً عادياً.');
    } catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
}
function ensureSafeParent(root, target) {
  const parent = path.dirname(target);
  fs.mkdirSync(parent, { recursive: true, mode: 0o700 });
  assertSafeFilesystemPath(root, target);
}
function atomicCopy(source, target, root) {
  ensureSafeParent(root, target);
  const temporary = target + '.restore-tmp-' + crypto.randomBytes(6).toString('hex');
  try {
    fs.copyFileSync(source, temporary, fs.constants.COPYFILE_EXCL);
    try { fs.chmodSync(temporary, 0o600); } catch {}
    fs.renameSync(temporary, target);
  } finally { try { fs.rmSync(temporary, { force: true }); } catch {} }
}
function atomicWritePrivate(target, content) {
  const temporary = target + '.tmp-' + crypto.randomBytes(6).toString('hex');
  let fd;
  try {
    fd = fs.openSync(temporary, 'wx', 0o600);
    fs.writeFileSync(fd, content);
    fs.fsyncSync(fd);
    fs.closeSync(fd); fd = undefined;
    fs.renameSync(temporary, target);
  } finally {
    if (fd !== undefined) try { fs.closeSync(fd); } catch {}
    try { fs.rmSync(temporary, { force: true }); } catch {}
  }
}
function writeRollbackManifest(rollbackDir, manifest) {
  atomicWritePrivate(path.join(rollbackDir, 'rollback.json'), JSON.stringify(manifest, null, 2));
}
function rollbackRestore({ dataDir, rollbackToken }) {
  const root = path.resolve(dataDir);
  const token = String(rollbackToken || '');
  if (!/^\.restore-rollback-[a-f0-9]{16}$/.test(token)) throw new Error('رمز التراجع عن الاستعادة غير صالح.');
  const rollbackDir = path.join(root, token);
  if (path.dirname(rollbackDir) !== root || !fs.existsSync(rollbackDir)) throw new Error('ملفات التراجع عن الاستعادة غير موجودة.');
  const committedMarker = path.join(rollbackDir, 'COMMITTED');
  if (fs.existsSync(committedMarker)) throw new Error('تم اعتماد الاستعادة بالفعل؛ لا يمكن التراجع عن نسخة معتمدة.');
  const manifestPath = path.join(rollbackDir, 'rollback.json');
  const manifest = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
  if (manifest.product !== 'Sada Iraq Restore Rollback' || !Array.isArray(manifest.targets)) throw new Error('سجل التراجع عن الاستعادة غير صالح.');
  for (const item of [...manifest.targets].reverse()) {
    const target = safeTarget(root, item.relative);
    assertSafeFilesystemPath(root, target);
    if (item.existed) {
      const backup = safeTarget(rollbackDir, item.backup);
      if (!fs.existsSync(backup)) throw new Error('ملف أمان مفقود أثناء التراجع: ' + item.relative); const backupStat=fs.lstatSync(backup);if(backupStat.isSymbolicLink()||!backupStat.isFile())throw new Error('ملف أمان غير صالح أثناء التراجع: '+item.relative);
      atomicCopy(backup, target, root);
    } else {
      try { fs.rmSync(target, { force: true }); } catch (error) { if (error.code !== 'ENOENT') throw error; }
    }
  }
  fs.rmSync(rollbackDir, { recursive: true, force: true });
  return { ok: true, rolledBack: true };
}
function finalizeRestore({ dataDir, rollbackToken }) {
  const root = path.resolve(dataDir), token = String(rollbackToken || '');
  if (!/^\.restore-rollback-[a-f0-9]{16}$/.test(token)) throw new Error('رمز إنهاء الاستعادة غير صالح.');
  const rollbackDir = path.join(root, token);
  if (path.dirname(rollbackDir) !== root) throw new Error('مجلد إنهاء الاستعادة غير صالح.');
  if (!fs.existsSync(path.join(rollbackDir, 'rollback.json'))) throw new Error('سجل التراجع غير موجود؛ لا يمكن اعتماد الاستعادة.');
  atomicWritePrivate(path.join(rollbackDir, 'COMMITTED'), new Date().toISOString());
  fs.rmSync(rollbackDir, { recursive: true, force: true });
  return { ok: true, finalized: true };
}
function recoverInterruptedRestores({ dataDir }) {
  const root=path.resolve(dataDir);if(!fs.existsSync(root))return {rolledBack:[],cleaned:[]};
  const rolledBack=[],cleaned=[];
  for(const name of fs.readdirSync(root)){
    if(!/^\.restore-rollback-[a-f0-9]{16}$/.test(name))continue;
    const dir=path.join(root,name),stat=fs.lstatSync(dir);
    if(stat.isSymbolicLink()||!stat.isDirectory())throw new Error('مجلد تراجع استعادة غير آمن: '+name);
    const committed=path.join(dir,'COMMITTED'),manifest=path.join(dir,'rollback.json');
    if(fs.existsSync(committed)){
      const markerStat=fs.lstatSync(committed);if(markerStat.isSymbolicLink()||!markerStat.isFile())throw new Error('علامة اعتماد الاستعادة غير صالحة: '+name);
      fs.rmSync(dir,{recursive:true,force:true});cleaned.push(name);continue;
    }
    if(!fs.existsSync(manifest)){
      // No rollback manifest means the transaction had not started mutating live files.
      fs.rmSync(dir,{recursive:true,force:true});cleaned.push(name);continue;
    }
    const manifestStat=fs.lstatSync(manifest);if(manifestStat.isSymbolicLink()||!manifestStat.isFile())throw new Error('سجل تراجع الاستعادة غير آمن: '+name);
    rollbackRestore({dataDir:root,rollbackToken:name});rolledBack.push(name);
  }
  return {rolledBack,cleaned};
}
function applyProviderCredentialSidecar(databasePath, sidecarBytes) {
  let payload;
  try { payload = JSON.parse(Buffer.from(sidecarBytes).toString('utf8')); }
  catch { throw new Error('ملف مفاتيح المزودين داخل النسخة غير صالح JSON.'); }
  const supportedFormats = new Set(['sada-provider-credentials-v1', 'sada-provider-credentials-v2']);
  if (!payload || !supportedFormats.has(String(payload.format || '')) || !Array.isArray(payload.providers) || payload.providers.length > 500) {
    throw new Error('صيغة ملف مفاتيح المزودين غير مدعومة أو عدد المزودين غير صالح.');
  }
  const isV2 = payload.format === 'sada-provider-credentials-v2';
  const providerIdIsSafe = value => /^[A-Za-z0-9_-]{1,96}$/.test(String(value || ''));
  const deletedProviderIds = Array.isArray(payload.deletedProviderIds) ? [...new Set(payload.deletedProviderIds.map(String))] : [];
  if (deletedProviderIds.some(id => !providerIdIsSafe(id))) throw new Error('قائمة المزودين المحذوفين تحتوي معرّفاً غير صالح.');
  const deleted = new Set(deletedProviderIds);
  const normalizedProviders = [];
  const seen = new Set();
  for (const raw of payload.providers) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) throw new Error('سجل مزود غير صالح داخل ملف المفاتيح.');
    const id = String(raw.id || '').trim();
    const name = String(raw.name || id).trim().slice(0, 160);
    const url = String(raw.url || '').trim().slice(0, 2048);
    const key = String(raw.key || '').trim();
    const keyEncrypted = String(raw.keyEncrypted || raw.encryptedKey || '').trim();
    if (!providerIdIsSafe(id) || seen.has(id)) throw new Error('معرّف مزود مكرر أو غير صالح داخل ملف المفاتيح.');
    if (raw.hasKey === true && !key && !keyEncrypted && !isV2) throw new Error('النسخة تعلن وجود مفتاح للمزود '+id+' لكن المفتاح غير موجود؛ أوقفنا الاستعادة دون إخفاء النقص.');
    if (key.length > 4096) throw new Error('مفتاح المزود '+id+' يتجاوز الحجم المسموح.');
    if (keyEncrypted && (keyEncrypted.length > 8192 || !/^[A-Za-z0-9_-]+$/.test(keyEncrypted))) throw new Error('الغلاف المشفر لمفتاح المزود '+id+' غير صالح.');
    if (url) {
      let parsed; try { parsed = new URL(url); } catch { throw new Error('رابط API للمزود '+id+' غير صالح في النسخة.'); }
      if (!['http:', 'https:'].includes(parsed.protocol) || parsed.username || parsed.password) throw new Error('رابط API للمزود '+id+' غير مسموح.');
    }
    seen.add(id);
    normalizedProviders.push({ id, name, url, key, keyEncrypted, hasKey: !!(key || keyEncrypted), credentialState: key ? 'plaintext-restorable' : (keyEncrypted ? 'encrypted-envelope-preserved' : 'missing'), requestFormat: ['json','form','auto'].includes(String(raw.requestFormat||'').toLowerCase()) ? String(raw.requestFormat).toLowerCase() : 'auto', source: String(raw.source||'backup').slice(0,40), updatedAt: String(raw.updatedAt||'') });
  }
  const { createLocalRtdb } = require('./local-rtdb');
  const db = createLocalRtdb({ filename: databasePath });
  let restored = 0, encryptedPreserved = 0, missingCredentials = 0;
  try {
    const prior = db.get('providers/runtime');
    const runtime = prior && typeof prior === 'object' && !Array.isArray(prior) ? prior : {};
    const providers = runtime.providers && typeof runtime.providers === 'object' && !Array.isArray(runtime.providers) ? { ...runtime.providers } : {};
    for (const provider of normalizedProviders) {
      const previous = providers[provider.id] && typeof providers[provider.id] === 'object' ? providers[provider.id] : {};
      const merged = { ...previous, id: provider.id, name: provider.name || previous.name || provider.id, url: provider.url || previous.url || '', requestFormat: provider.requestFormat, source: provider.source || previous.source || 'backup', hasKey: provider.hasKey, credentialState: provider.credentialState };
      if (provider.key) {
        merged.key = provider.key;
        delete merged.keyEncrypted;
        delete merged.encryptedKey;
        delete merged.apiKey;
        merged.restoredFromPlainBackup = true;
        restored++;
      } else if (provider.keyEncrypted) {
        // Preserve an encrypted envelope byte-for-byte when the archive host no longer
        // has the original encryption key. The admin can re-enter the provider key later.
        delete merged.key;
        delete merged.apiKey;
        delete merged.encryptedKey;
        merged.keyEncrypted = provider.keyEncrypted;
        merged.hasKey = true;
        merged.credentialState = 'encrypted-envelope-preserved';
        merged.restoredFromPlainBackup = false;
        encryptedPreserved++;
      } else {
        delete merged.key;
        delete merged.apiKey;
        delete merged.encryptedKey;
        if (!merged.keyEncrypted) merged.hasKey = false;
        merged.credentialState = merged.keyEncrypted ? 'encrypted-envelope-preserved' : 'missing';
        if (merged.keyEncrypted) encryptedPreserved++;
        else missingCredentials++;
      }
      providers[provider.id] = merged;
    }
    const activeCandidate = Array.isArray(payload.activeProviders) ? payload.activeProviders.map(String) : [];
    const activeProviders = activeCandidate.filter(id => providers[id] && providers[id].url && (providers[id].key || providers[id].keyEncrypted) && !deleted.has(id));
    const requestedActive = String(payload.activeProvider || '').trim();
    const activeProvider = activeProviders.includes(requestedActive) ? requestedActive : (activeProviders[0] || '');
    const next = {
      ...runtime,
      activeProvider,
      activeProviders,
      providers,
      deletedProviderIds,
      storedSecretFormat: 'provider-credential-sidecar-v2',
      providerCredentialsRestoredAt: new Date().toISOString()
    };
    db.set('providers/runtime', next);
    db._db.exec('PRAGMA wal_checkpoint(TRUNCATE)');
  } finally { db.close(); }
  return { restored, encryptedPreserved, missingCredentials, providerCount: normalizedProviders.length };
}

function restore({ archivePath, dataDir, backupKey, replace = false }) {
  const root = path.resolve(dataDir);
  if (!root || root === path.parse(root).root) throw new Error('SADA_DATA_DIR غير مضبوط على مجلد بيانات مخصص مثل /data.');
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  const zip = decryptArchive(archivePath, backupKey);
  const entries = unzipEntries(zip);
  const manifestBytes = entries.get('manifest.json');
  if (!manifestBytes) throw new Error('ملف manifest.json غير موجود.');
  const manifest = JSON.parse(manifestBytes.toString('utf8'));
  if (manifest.product !== 'Sada Iraq' || Number(manifest.archiveVersion) !== 1) throw new Error('هذه النسخة ليست نسخة قاعدة بيانات صدى العراق مدعومة.');
  const database = entries.get('database/sadairaq.sqlite') || entries.get('sadairaq.sqlite');
  if (!database || database.length < 100) throw new Error('ملف قاعدة SQLite غير موجود أو فارغ.');
  const databaseDir = path.join(root, 'database');
  fs.mkdirSync(databaseDir, { recursive: true, mode: 0o700 });
  const dbTarget = path.join(databaseDir, 'sadairaq.sqlite');
  const legacyDbTarget = path.join(root, 'sadairaq.sqlite');
  if (fs.existsSync(legacyDbTarget) && !fs.existsSync(dbTarget) && !replace) throw new Error('توجد قاعدة SQLite قديمة في جذر مجلد البيانات؛ انقلها إلى database/ أولاً أو استخدم استعادة مؤكدة بعد أخذ نسخة أمان.');
  if (fs.existsSync(dbTarget) && !replace) throw new Error('توجد قاعدة بيانات حالية. خذ نسخة منها ثم أعد الأمر مع --replace إذا كنت متأكداً.');
  const staging = path.join(root, '.restore-staging-' + crypto.randomBytes(6).toString('hex'));
  fs.mkdirSync(staging, { recursive: true, mode: 0o700 });
  let rollbackToken = '', applied = false;
  try {
    const stagedDb = path.join(staging, 'sadairaq.sqlite');
    fs.writeFileSync(stagedDb, database, { mode: 0o600, flag: 'wx' });
    const providerSidecar = entries.get('secrets/provider-credentials.json');
    const providerRestore = providerSidecar ? applyProviderCredentialSidecar(stagedDb, providerSidecar) : { restored: 0, encryptedPreserved: 0, missingCredentials: 0, providerCount: 0 };
    const check = new DatabaseSync(stagedDb, { readOnly: true });
    try {
      const integrity = check.prepare('PRAGMA integrity_check').get();
      if (String(integrity?.integrity_check || '').toLowerCase() !== 'ok') throw new Error('قاعدة SQLite المستعادة فشلت في اختبار integrity_check.');
      const table = check.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name='rtdb_nodes'").get();
      if (!table) throw new Error('ملف SQLite لا يحتوي مخطط صدى العراق المتوقع.');
    } finally { check.close(); }
    const fileRows = [];
    for (const [name, bytes] of entries) {
      if (!name.startsWith('data/')) continue;
      const rel = name.slice(5); if (!rel) continue;
      const target = safeTarget(root, rel);
      if (rel === 'database/sadairaq.sqlite' || /^database\/sadairaq\.sqlite-(?:wal|shm)$/i.test(rel)) throw new Error('ملف النسخة يحتوي قاعدة SQLite مكررة ضمن مجلد data/.');
      const staged = safeTarget(staging, 'data/' + rel);
      ensureSafeParent(staging, staged);
      fs.writeFileSync(staged, bytes, { mode: 0o600, flag: 'wx' });
      assertSafeFilesystemPath(root, target);
      fileRows.push({ relative: rel, staged, target });
    }
    // Reject file/directory prefix collisions inside the archive before touching live data.
    const archiveFiles=new Set(fileRows.map(row=>row.relative));
    for(const relative of archiveFiles){const parts=relative.split('/');for(let i=1;i<parts.length;i++){const parent=parts.slice(0,i).join('/');if(archiveFiles.has(parent))throw new Error('النسخة تحتوي تعارضاً بين ملف ومجلد: '+parent);}}
    let restoredFiles = 0, skippedFiles = 0;
    if (!replace) {
      for (const row of fileRows) if (fs.existsSync(row.target)) skippedFiles++;
      // Existing data files are preserved in non-replacing mode.
    }
    if (replace) {
      rollbackToken = '.restore-rollback-' + crypto.randomBytes(8).toString('hex');
      const rollbackDir = path.join(root, rollbackToken), backupDir = path.join(rollbackDir, 'files');
      try {
        fs.mkdirSync(backupDir, { recursive: true, mode: 0o700 });
        const targets = [];
        const dbTargets = ['database/sadairaq.sqlite', 'database/sadairaq.sqlite-wal', 'database/sadairaq.sqlite-shm'];
        for (const relative of [...dbTargets, ...fileRows.map(x => x.relative)]) {
          const target = safeTarget(root, relative);
          assertSafeFilesystemPath(root, target);
          const existed = fs.existsSync(target);
          let backup = '';
          if (existed) {
            backup = 'files/' + String(targets.length).padStart(5, '0') + '.bin';
            const backupPath = safeTarget(rollbackDir, backup);
            fs.mkdirSync(path.dirname(backupPath), { recursive: true, mode: 0o700 });
            fs.copyFileSync(target, backupPath, fs.constants.COPYFILE_EXCL);
            try { fs.chmodSync(backupPath, 0o600); } catch {}
          }
          targets.push({ relative, existed, backup });
        }
        writeRollbackManifest(rollbackDir, { product: 'Sada Iraq Restore Rollback', version: 1, createdAt: new Date().toISOString(), targets });
      } catch (backupError) {
        try { fs.rmSync(rollbackDir, { recursive: true, force: true }); } catch {}
        rollbackToken='';
        throw new Error('تعذر إنشاء نسخة التراجع الكاملة؛ لم يتم تغيير قاعدة البيانات: '+String(backupError.message||backupError).slice(0,180));
      }
    }
    try {
      const dbTemporary = dbTarget + '.restore-tmp-' + crypto.randomBytes(6).toString('hex');
      ensureSafeParent(root, dbTarget);
      try { fs.copyFileSync(stagedDb, dbTemporary, fs.constants.COPYFILE_EXCL); fs.renameSync(dbTemporary, dbTarget); }
      finally { try { fs.rmSync(dbTemporary, { force: true }); } catch {} }
      applied = true;
      if (replace) {
        for (const suffix of ['-wal', '-shm']) try { fs.rmSync(dbTarget + suffix, { force: true }); } catch {}
      }
      for (const row of fileRows) {
        if (!replace && fs.existsSync(row.target)) continue;
        atomicCopy(row.staged, row.target, root);
        restoredFiles++;
      }
    } catch (applyError) {
      if (rollbackToken) {
        try { rollbackRestore({ dataDir: root, rollbackToken }); rollbackToken = ''; }
        catch (rollbackError) { applyError.rollbackToken = rollbackToken; applyError.message += '؛ فشل التراجع الكامل: ' + String(rollbackError.message || rollbackError).slice(0, 180); }
      }
      throw applyError;
    }
    return { ok: true, buildId: manifest.buildId, createdAt: manifest.createdAt, databasePath: dbTarget, restoredFiles, skippedFiles, skippedSensitiveFiles: (entries.skippedSensitiveFiles || []).slice(), providerCredentialsIncluded: !!providerSidecar, providerCredentialsRestored: Number(providerRestore.restored || 0), providerCredentialsEncryptedPreserved: Number(providerRestore.encryptedPreserved || 0), providerCredentialsMissing: Number(providerRestore.missingCredentials || 0), restoredProviderCount: Number(providerRestore.providerCount || 0), replace, rollbackToken: rollbackToken || null };
  } finally { try { fs.rmSync(staging, { recursive: true, force: true }); } catch {} }
}
if (require.main === module) {
  const archivePath = process.argv[2];
  const replace = process.argv.includes('--replace');
  try {
    if (!archivePath) throw new Error('الاستخدام: SADA_DATA_DIR=/data node restore-database-backup.js backup.zip [--replace]؛ للنسخ القديمة ZIP.ENC أضف مفتاح النسخة الأصلي SADA_DATABASE_BACKUP_KEY.');
    const result = restore({ archivePath, dataDir: process.env.SADA_DATA_DIR || process.env.DATA_DIR || '/data', backupKey: process.env.SADA_DATABASE_BACKUP_KEY, replace });
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
  } catch (error) { process.stderr.write('[RESTORE_FAILED] ' + String(error.message || error) + '\n'); process.exitCode = 1; }
}
module.exports = { decryptArchive, unzipEntries, restore, rollbackRestore, finalizeRestore, recoverInterruptedRestores };
