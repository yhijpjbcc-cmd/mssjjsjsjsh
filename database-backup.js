'use strict';
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const zlib = require('node:zlib');

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
    table[n] = c >>> 0;
  }
  return table;
})();
function crc32(buffer) {
  let crc = 0xFFFFFFFF;
  for (const byte of buffer) crc = CRC_TABLE[(crc ^ byte) & 0xFF] ^ (crc >>> 8);
  return (crc ^ 0xFFFFFFFF) >>> 0;
}
function dosDateTime(date = new Date()) {
  const year = Math.max(1980, date.getFullYear());
  return {
    date: ((year - 1980) << 9) | ((date.getMonth() + 1) << 5) | date.getDate(),
    time: (date.getHours() << 11) | (date.getMinutes() << 5) | Math.floor(date.getSeconds() / 2)
  };
}
function zipBuffer(entries) {
  if (!Array.isArray(entries) || entries.length > 65535) throw new Error('عدد ملفات النسخة الاحتياطية غير صالح.');
  const localParts = [], centralParts = [];
  let offset = 0;
  const stamp = dosDateTime();
  for (const entry of entries) {
    const name = Buffer.from(String(entry.name || '').replace(/\\/g, '/').replace(/^\/+/, ''), 'utf8');
    const data = Buffer.isBuffer(entry.data) ? entry.data : Buffer.from(entry.data || '');
    if (!name.length || name.length > 65535 || data.length > 0xFFFFFFFF) throw new Error('اسم أو حجم ملف النسخة الاحتياطية غير صالح.');
    const compressed = zlib.deflateRawSync(data, { level: 9 });
    const crc = crc32(data);
    const local = Buffer.alloc(30 + name.length);
    local.writeUInt32LE(0x04034b50, 0); local.writeUInt16LE(20, 4); local.writeUInt16LE(0x0800, 6);
    local.writeUInt16LE(8, 8); local.writeUInt16LE(stamp.time, 10); local.writeUInt16LE(stamp.date, 12);
    local.writeUInt32LE(crc, 14); local.writeUInt32LE(compressed.length, 18); local.writeUInt32LE(data.length, 22);
    local.writeUInt16LE(name.length, 26); local.writeUInt16LE(0, 28); name.copy(local, 30);
    localParts.push(local, compressed);
    const central = Buffer.alloc(46 + name.length);
    central.writeUInt32LE(0x02014b50, 0); central.writeUInt16LE(20, 4); central.writeUInt16LE(20, 6);
    central.writeUInt16LE(0x0800, 8); central.writeUInt16LE(8, 10); central.writeUInt16LE(stamp.time, 12); central.writeUInt16LE(stamp.date, 14);
    central.writeUInt32LE(crc, 16); central.writeUInt32LE(compressed.length, 20); central.writeUInt32LE(data.length, 24);
    central.writeUInt16LE(name.length, 28); central.writeUInt16LE(0, 30); central.writeUInt16LE(0, 32);
    central.writeUInt16LE(0, 34); central.writeUInt16LE(0, 36); central.writeUInt32LE(0, 38); central.writeUInt32LE(offset, 42); name.copy(central, 46);
    centralParts.push(central);
    offset += local.length + compressed.length;
  }
  const centralDirectory = Buffer.concat(centralParts);
  const eocd = Buffer.alloc(22);
  eocd.writeUInt32LE(0x06054b50, 0); eocd.writeUInt16LE(0, 4); eocd.writeUInt16LE(0, 6);
  eocd.writeUInt16LE(entries.length, 8); eocd.writeUInt16LE(entries.length, 10);
  eocd.writeUInt32LE(centralDirectory.length, 12); eocd.writeUInt32LE(offset, 16); eocd.writeUInt16LE(0, 20);
  return Buffer.concat([...localParts, centralDirectory, eocd]);
}
function encryptBackup(zip, secret) {
  const password = String(secret || '');
  if (password.length < 24) throw new Error('مفتاح تشفير النسخ الاحتياطية SADA_DATABASE_BACKUP_KEY مطلوب ويجب أن يكون 24 حرفاً على الأقل.');
  const key = crypto.scryptSync(password, 'SadaIraq|database-backup|v1', 32);
  const iv = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
  const encrypted = Buffer.concat([cipher.update(zip), cipher.final()]);
  const tag = cipher.getAuthTag();
  return Buffer.concat([Buffer.from('SADAENC1', 'ascii'), iv, tag, encrypted]);
}
function collectDataFiles(dataDir, options = {}) {
  const excludeNames = new Set([
    'sadairaq.sqlite', 'sadairaq.sqlite-wal', 'sadairaq.sqlite-shm',
    'firebase-service-account.json', 'firebase-connection.json',
    '.sada-database-backup-key', '.sada-session-secret', '.sada-encryption-key', '.env', '.env.local', '.env.production',
    'id_rsa', 'id_ed25519', 'private-key.pem'
  ]);
  // When SQLite is the declared source of truth, catalog roots are already inside
  // sadairaq.sqlite and must not be duplicated as separate JSON files in the archive.
  // Firebase-primary deployments keep the legacy JSON export in backups until migration.
  if (options.singleSourceCatalog === true) {
    for (const name of ['services.json', 'category_meta.json', 'provider_services.json', 'free_services.json', 'manual_services.json', 'free_service_groups.json', 'catalog_settings.json']) excludeNames.add(name);
  }
  const excludedDirs = new Set(['database-backups', 'backups', 'catalog-backups', 'tmp', 'temp']);
  const files = [];
  function walk(current, relative) {
    for (const name of fs.readdirSync(current)) {
      if (excludedDirs.has(name)) continue;
      const full = path.join(current, name), rel = relative ? relative + '/' + name : name;
      const stat = fs.lstatSync(full);
      if (stat.isSymbolicLink()) continue;
      if (stat.isDirectory()) walk(full, rel);
      else if (stat.isFile() && !excludeNames.has(name.toLowerCase()) && !/^\.env(?:\.|$)/i.test(name) && !/\.(?:tmp|lock|zip|enc|pem|p12|pfx)$/i.test(name) && !/\.corrupt-.*\.bak$/i.test(name)) {
        files.push({ name: 'data/' + rel, data: fs.readFileSync(full) });
      }
    }
  }
  if (fs.existsSync(dataDir)) walk(dataDir, '');
  return files;
}

function makeZipArchive({ sqliteSnapshotPath, dataDir, buildId, databaseStatus, databaseSummary = null, singleSourceCatalog = false, providerCredentials = null }) {
  const now = new Date();
  const stamp = now.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
  const manifest = {
    product: 'Sada Iraq',
    archiveVersion: 1,
    createdAt: now.toISOString(),
    buildId: String(buildId || ''),
    archiveFormat: 'zip',
    encrypted: false,
    database: databaseStatus || {},
    summary: databaseSummary && typeof databaseSummary === 'object' ? databaseSummary : {},
    contents: ['database/sadairaq.sqlite', 'data/*', ...(providerCredentials ? ['secrets/provider-credentials.json (plaintext API credentials and/or encrypted credential envelopes)'] : [])],
    providerCredentials: providerCredentials ? { included: true, format: String(providerCredentials.format || 'sada-provider-credentials-v1'), count: Array.isArray(providerCredentials.providers) ? providerCredentials.providers.length : 0, storage: 'plaintext-keys-plus-preserved-encrypted-envelopes-inside-unencrypted-zip', summary: providerCredentials.summary || {} } : { included: false },
    securityWarning: providerCredentials ? 'This ZIP may contain provider API credentials in plaintext as well as encrypted credential envelopes. Anyone who obtains plaintext keys may use those provider accounts. Store it privately and never publish or forward it.' : 'No provider credential sidecar is included.',
    excluded: ['firebase-service-account.json', 'firebase-connection.json', '.sada-database-backup-key', '.sada-session-secret', '.sada-encryption-key', '.env and private key files', 'SQLite WAL/SHM temporary files', ...(singleSourceCatalog ? ['legacy catalog JSON mirrors (services/categories/providers/settings); these roots are stored inside sadairaq.sqlite'] : [])],
    catalogStorage: singleSourceCatalog ? 'sqlite-single-source' : 'legacy-json-export-included-for-firebase-primary-migration',
    restore: 'ارفع ملف ZIP إلى لوحة إدارة صدى العراق، ثم اضغط «فحص الملف واستعادة كل البيانات». لا يحتاج استرجاع هذا الملف إلى ربط بوت تيليجرام أو إرسال /start.'
  };
  const entries = [
    { name: 'manifest.json', data: Buffer.from(JSON.stringify(manifest, null, 2), 'utf8') },
    { name: 'database/sadairaq.sqlite', data: fs.readFileSync(sqliteSnapshotPath) },
    ...(providerCredentials ? [{ name: 'secrets/provider-credentials.json', data: Buffer.from(JSON.stringify(providerCredentials, null, 2), 'utf8') }] : []),
    ...collectDataFiles(dataDir, { singleSourceCatalog })
  ];
  const zip = zipBuffer(entries);
  return { buffer: zip, filename: `SadaIraq_Database_${stamp}.zip`, zipBytes: zip.length, encryptedBytes: 0, fileCount: entries.length, manifest, encrypted: false, providerCredentialsIncluded: !!providerCredentials, providerCredentialCount: Array.isArray(providerCredentials?.providers) ? providerCredentials.providers.length : 0, providerCredentialSummary: providerCredentials?.summary || {} };
}

function makeEncryptedArchive({ sqliteSnapshotPath, dataDir, buildId, databaseStatus, databaseSummary = null, backupKey, singleSourceCatalog = false }) {
  const now = new Date();
  const stamp = now.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}Z$/, 'Z');
  const manifest = {
    product: 'Sada Iraq',
    archiveVersion: 1,
    createdAt: now.toISOString(),
    buildId: String(buildId || ''),
    database: databaseStatus || {},
    summary: databaseSummary && typeof databaseSummary === 'object' ? databaseSummary : {},
    contents: ['database/sadairaq.sqlite', 'data/*'],
    excluded: ['firebase-service-account.json', 'firebase-connection.json', '.sada-database-backup-key', '.sada-session-secret', '.sada-encryption-key', '.env and private key files', 'SQLite WAL/SHM temporary files', ...(singleSourceCatalog ? ['legacy catalog JSON mirrors (services/categories/providers/settings); these roots are stored inside sadairaq.sqlite'] : [])],
    catalogStorage: singleSourceCatalog ? 'sqlite-single-source' : 'legacy-json-export-included-for-firebase-primary-migration',
    restore: 'فك تشفير الأرشيف أولاً، ثم استخرج database/sadairaq.sqlite وضعه داخل مجلد database في Railway Volume. انسخ ملفات مجلد data/ إلى مسار البيانات نفسه بعد أخذ نسخة من الملفات الحالية.'
  };
  const entries = [
    { name: 'manifest.json', data: Buffer.from(JSON.stringify(manifest, null, 2), 'utf8') },
    { name: 'database/sadairaq.sqlite', data: fs.readFileSync(sqliteSnapshotPath) },
    ...collectDataFiles(dataDir, { singleSourceCatalog })
  ];
  const zip = zipBuffer(entries);
  const encrypted = encryptBackup(zip, backupKey);
  return { buffer: encrypted, filename: `SadaIraq_Database_${stamp}.zip.enc`, zipBytes: zip.length, encryptedBytes: encrypted.length, fileCount: entries.length, manifest };
}
async function runPredeployBackup(){
  let configuredBase=String(process.env.SADA_PREDEPLOY_BACKUP_URL||'').trim();
  const publicDomain=String(process.env.RAILWAY_PUBLIC_DOMAIN||'').trim();
  const privateDomain=String(process.env.RAILWAY_PRIVATE_DOMAIN||'').trim();
  if(!configuredBase&&publicDomain)configuredBase=/^https?:\/\//i.test(publicDomain)?publicDomain:'https://'+publicDomain;
  if(!configuredBase&&privateDomain)configuredBase='http://'+privateDomain+':'+String(process.env.PORT||3000);
  const secret=String(process.env.SADA_PREDEPLOY_BACKUP_SECRET||'').trim();
  if(!configuredBase)throw new Error('تعذر تحديد عنوان الخدمة القديمة تلقائياً. اضبط SADA_PREDEPLOY_BACKUP_URL أو تأكد من وجود RAILWAY_PUBLIC_DOMAIN.');
  if(secret.length<32)throw new Error('قبل أول نشر، أضف SADA_PREDEPLOY_BACKUP_SECRET في Railway بقيمة عشوائية لا تقل عن 32 حرفاً.');
  let base;
  try{base=new URL(configuredBase);}catch(_){throw new Error('رابط النسخ الاحتياطي ليس رابطاً صالحاً.');}
  const privateRailwayHost=/\.railway\.internal$/i.test(base.hostname);
  const testLoopback=process.env.NODE_ENV==='test'&&['127.0.0.1','localhost'].includes(base.hostname);
  if(base.protocol!=='https:'&&!(base.protocol==='http:'&&(privateRailwayHost||testLoopback)))throw new Error('رابط النسخ يجب أن يستخدم HTTPS، أو نطاق Railway الداخلي عبر HTTP.');
  const endpoint=new URL('/api/internal/predeploy/database-backup',base);
  const pkg=JSON.parse(fs.readFileSync(path.join(__dirname,'package.json'),'utf8'));
  const controller=new AbortController();
  const timeout=Number(process.env.SADA_PREDEPLOY_BACKUP_TIMEOUT_MS||75000);
  const timer=setTimeout(()=>controller.abort(),Math.max(15000,Math.min(120000,timeout)));
  try{
    const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json','Accept':'application/json','X-Sada-Predeploy-Secret':secret},body:JSON.stringify({targetBuildId:String(pkg.buildId||'')}),signal:controller.signal,redirect:'error'});
    const text=await response.text();let result={};try{result=text?JSON.parse(text):{}}catch(_){result={error:text.slice(0,180)}}
    if(!response.ok||result.ok!==true||!result.backup?.filename||!result.backup?.telegramMessageId||!result.backup?.telegramFileId){throw new Error(result.error||('تعذر تأكيد استلام ملف قاعدة البيانات الفعلي قبل التحديث — HTTP '+response.status));}
    process.stdout.write('[PREDEPLOY_BACKUP_OK] تم إرسال النسخة السابقة إلى Telegram قبل تفعيل الإصدار الجديد.\n');
    process.stdout.write('File: '+String(result.backup.filename)+'\n');
    process.stdout.write('Telegram message: '+String(result.backup.telegramMessageId)+'\n');
    process.stdout.write('Telegram document: confirmed\n');
    process.stdout.write('Previous build: '+String(result.previousBuildId||'unknown')+'\n');
    process.stdout.write('Target build: '+String(result.targetBuildId||pkg.buildId||'unknown')+'\n');
    return result;
  }finally{clearTimeout(timer);}
}
module.exports = { zipBuffer, encryptBackup, collectDataFiles, makeZipArchive, makeEncryptedArchive, runPredeployBackup };
if(require.main===module&&process.argv.includes('--predeploy')){
  runPredeployBackup().catch(error=>{process.stderr.write('[PREDEPLOY_BACKUP_FAILED] '+String(error?.message||error)+'\n');process.exitCode=1;});
}
