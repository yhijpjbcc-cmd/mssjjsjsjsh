'use strict';

// Restore a Sada Iraq encrypted Telegram backup into the persistent data directory.
// Usage: SADA_DATABASE_BACKUP_KEY=... SADA_DATA_DIR=/data node restore-database-backup.js backup.zip.enc [--replace]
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
  const files = new Map(); let pos = cdOffset, total = 0;
  for (let i = 0; i < count; i++) {
    if (buffer.readUInt32LE(pos) !== 0x02014b50) throw new Error('فهرس ZIP تالف.');
    const flags = buffer.readUInt16LE(pos + 8), method = buffer.readUInt16LE(pos + 10), crc = buffer.readUInt32LE(pos + 16);
    const compressedSize = buffer.readUInt32LE(pos + 20), size = buffer.readUInt32LE(pos + 24);
    const nameLen = buffer.readUInt16LE(pos + 28), extraLen = buffer.readUInt16LE(pos + 30), commentLen = buffer.readUInt16LE(pos + 32), offset = buffer.readUInt32LE(pos + 42);
    const name = buffer.subarray(pos + 46, pos + 46 + nameLen).toString('utf8');
    pos += 46 + nameLen + extraLen + commentLen;
    if (!name || name.startsWith('/') || name.split(/[\\/]/).includes('..') || /[\u0000-\u001f]/.test(name)) throw new Error('النسخة تحتوي مسار ملف غير آمن.');
    if (name.endsWith('/')) continue;
    if ((flags & 1) || size > 100 * 1024 * 1024) throw new Error('ملف داخلي مشفر بكلمة مرور أو يتجاوز الحد المسموح.');
    total += size; if (total > 300 * 1024 * 1024) throw new Error('الحجم الإجمالي بعد فك الضغط يتجاوز 300 ميغابايت.');
    if (buffer.readUInt32LE(offset) !== 0x04034b50) throw new Error('رأس ملف ZIP الداخلي تالف.');
    const localNameLen = buffer.readUInt16LE(offset + 26), localExtraLen = buffer.readUInt16LE(offset + 28);
    const start = offset + 30 + localNameLen + localExtraLen, end = start + compressedSize;
    if (end > buffer.length) throw new Error('بيانات ملف داخل ZIP غير مكتملة.');
    const compressed = buffer.subarray(start, end);
    const out = method === 0 ? Buffer.from(compressed) : method === 8 ? zlib.inflateRawSync(compressed, { maxOutputLength: 100 * 1024 * 1024 }) : null;
    if (!out || out.length !== size || crc32(out) !== crc) throw new Error('تعذر التحقق من سلامة الملف: ' + name);
    files.set(name.replace(/\\/g, '/'), out);
  }
  return files;
}
function safeTarget(root, relative) {
  const normalized = String(relative || '').replace(/\\/g, '/');
  if (!normalized || normalized.startsWith('/') || normalized.split('/').some(x => !x || x === '.' || x === '..')) throw new Error('مسار استعادة غير صالح.');
  const target = path.resolve(root, ...normalized.split('/'));
  const rel = path.relative(root, target);
  if (rel.startsWith('..') || path.isAbsolute(rel)) throw new Error('مسار الاستعادة خارج مجلد البيانات.');
  return target;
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
  const databaseDir=path.join(root,'database');
  fs.mkdirSync(databaseDir,{recursive:true,mode:0o700});
  const dbTarget = path.join(databaseDir, 'sadairaq.sqlite');
  const legacyDbTarget=path.join(root,'sadairaq.sqlite');
  if(fs.existsSync(legacyDbTarget)&&!fs.existsSync(dbTarget)&&!replace)throw new Error('توجد قاعدة SQLite قديمة في جذر مجلد البيانات؛ انقلها إلى database/ أولاً أو استخدم استعادة مؤكدة بعد أخذ نسخة أمان.');
  if (fs.existsSync(dbTarget) && !replace) throw new Error('توجد قاعدة بيانات حالية. خذ نسخة منها ثم أعد الأمر مع --replace إذا كنت متأكداً.');
  const staging = path.join(root, '.restore-staging-' + crypto.randomBytes(6).toString('hex'));
  fs.mkdirSync(staging, { recursive: true, mode: 0o700 });
  try {
    const stagedDb = path.join(staging, 'sadairaq.sqlite');
    fs.writeFileSync(stagedDb, database, { mode: 0o600, flag: 'wx' });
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
      const staged = safeTarget(staging, 'data/' + rel);
      fs.mkdirSync(path.dirname(staged), { recursive: true, mode: 0o700 });
      fs.writeFileSync(staged, bytes, { mode: 0o600, flag: 'wx' });
      fileRows.push({ staged, target: safeTarget(root, rel) });
    }
    if (fs.existsSync(dbTarget)) {
      const old = dbTarget + '.pre-restore-' + new Date().toISOString().replace(/[:.]/g, '-');
      fs.renameSync(dbTarget, old);
      for (const suffix of ['-wal', '-shm']) if (fs.existsSync(dbTarget + suffix)) fs.renameSync(dbTarget + suffix, old + suffix);
    }
    fs.renameSync(stagedDb, dbTarget);
    let restoredFiles = 0, skippedFiles = 0;
    for (const row of fileRows) {
      fs.mkdirSync(path.dirname(row.target), { recursive: true, mode: 0o700 });
      if (fs.existsSync(row.target) && !replace) { skippedFiles++; continue; }
      if (fs.existsSync(row.target)) fs.copyFileSync(row.target, row.target + '.pre-restore-' + Date.now());
      fs.copyFileSync(row.staged, row.target); try { fs.chmodSync(row.target, 0o600); } catch {}
      restoredFiles++;
    }
    return { ok: true, buildId: manifest.buildId, createdAt: manifest.createdAt, databasePath: dbTarget, restoredFiles, skippedFiles, replace };
  } finally { try { fs.rmSync(staging, { recursive: true, force: true }); } catch {} }
}
if (require.main === module) {
  const archivePath = process.argv[2];
  const replace = process.argv.includes('--replace');
  try {
    if (!archivePath) throw new Error('الاستخدام: SADA_DATABASE_BACKUP_KEY=... SADA_DATA_DIR=/data node restore-database-backup.js backup.zip.enc [--replace]');
    const result = restore({ archivePath, dataDir: process.env.SADA_DATA_DIR || process.env.DATA_DIR || '/data', backupKey: process.env.SADA_DATABASE_BACKUP_KEY, replace });
    process.stdout.write(JSON.stringify(result, null, 2) + '\n');
  } catch (error) { process.stderr.write('[RESTORE_FAILED] ' + String(error.message || error) + '\n'); process.exitCode = 1; }
}
module.exports = { decryptArchive, unzipEntries, restore };
