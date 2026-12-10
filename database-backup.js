'use strict';
const fs = require('node:fs');
const path = require('node:path');
const zlib = require('node:zlib');
const crypto = require('node:crypto');
const { parseServiceAccount, normalizeDatabaseUrl } = require('./firebase-rtdb-mirror');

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

function makeZipArchive({ sqliteSnapshotPath, dataDir, buildId, databaseStatus, databaseSummary = null, singleSourceCatalog = false, providerCredentials = null, firebaseSync = null }) {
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
    contents: ['database/sadairaq.sqlite', 'data/*', ...(providerCredentials ? ['secrets/provider-credentials.json (plaintext API credentials)'] : [])],
    providerCredentials: providerCredentials ? { included: true, format: String(providerCredentials.format || 'sada-provider-credentials-v1'), count: Array.isArray(providerCredentials.providers) ? providerCredentials.providers.length : 0, storage: 'plaintext-inside-unencrypted-zip' } : { included: false },
    securityWarning: providerCredentials ? 'This ZIP contains provider API credentials in plaintext. Anyone who obtains the file may use those provider accounts. Store it privately and never publish or forward it.' : 'No provider credential sidecar is included.',
    excluded: ['firebase-service-account.json', 'firebase-connection.json', '.sada-database-backup-key', '.sada-session-secret', '.sada-encryption-key', '.env and private key files', 'SQLite WAL/SHM temporary files', ...(singleSourceCatalog ? ['legacy catalog JSON mirrors (services/categories/providers/settings); these roots are stored inside sadairaq.sqlite'] : [])],
    catalogStorage: firebaseSync?.enabled === true ? 'firebase-realtime-database-authoritative+sqlite-hot-cache' : (singleSourceCatalog ? 'sqlite-single-source' : 'legacy-json-export-included'),
    cloudDatabase: firebaseSync?.enabled === true ? {
      provider: 'Firebase Realtime Database',
      synchronizedBeforeSnapshot: true,
      pendingWrites: Number(firebaseSync.pending || 0),
      syncedWrites: Number(firebaseSync.synced || 0),
      lastSuccessAt: firebaseSync.lastSuccessAt || null
    } : { provider: 'not-connected', synchronizedBeforeSnapshot: false },
    restore: 'ارفع ملف ZIP إلى لوحة إدارة صدى العراق، ثم اضغط «فحص الملف واستعادة كل البيانات». عند وجود اتصال Firebase سيتم نشر الجذور المستعادة إلى Firebase قبل إعلان نجاح الاستعادة. لا يحتاج استرجاع هذا الملف إلى ربط بوت تيليجرام أو إرسال /start.'
  };
  const entries = [
    { name: 'manifest.json', data: Buffer.from(JSON.stringify(manifest, null, 2), 'utf8') },
    { name: 'database/sadairaq.sqlite', data: fs.readFileSync(sqliteSnapshotPath) },
    ...(providerCredentials ? [{ name: 'secrets/provider-credentials.json', data: Buffer.from(JSON.stringify(providerCredentials, null, 2), 'utf8') }] : []),
    ...collectDataFiles(dataDir, { singleSourceCatalog })
  ];
  const zip = zipBuffer(entries);
  return { buffer: zip, filename: `SadaIraq_Database_${stamp}.zip`, zipBytes: zip.length, encryptedBytes: 0, fileCount: entries.length, manifest, encrypted: false, providerCredentialsIncluded: !!providerCredentials, providerCredentialCount: Array.isArray(providerCredentials?.providers) ? providerCredentials.providers.length : 0 };
}


function predeployDataDirectory(env = process.env, root = __dirname) {
  return path.resolve(env.SADA_DATA_DIR || env.DATA_DIR || (env.RAILWAY_VOLUME_MOUNT_PATH ? path.join(env.RAILWAY_VOLUME_MOUNT_PATH, 'sada-data') : (env.SADA_NETLIFY_FUNCTION === 'true' ? path.join(require('node:os').tmpdir(), 'sada-iraq-netlify-data') : path.join(root, 'data'))));
}
function resolvePredeploySecret(env = process.env, root = __dirname) {
  const direct = String(env.SADA_PREDEPLOY_BACKUP_SECRET || env.SESSION_SECRET || '').trim();
  if (direct.length >= 32) return direct;
  const dataDir = predeployDataDirectory(env, root);
  const volumeRoot = String(env.RAILWAY_VOLUME_MOUNT_PATH || env.SADA_VOLUME_MOUNT_PATH || '').trim();
  const insideVolume = (() => {
    if (!volumeRoot) return false;
    const relative = path.relative(path.resolve(volumeRoot), path.resolve(dataDir));
    return relative === '' || (relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative));
  })();
  const readSessionFile = () => {
    try {
      const value = String(fs.readFileSync(path.join(dataDir, '.sada-session-secret'), 'utf8') || '').trim();
      return value.length >= 32 ? value : '';
    } catch (_) { return ''; }
  };
  // Match the server's exact key order and derivation so the old release accepts the
  // signed pre-deploy request even when SESSION_SECRET is intentionally not an env var.
  if (insideVolume) {
    const stored = readSessionFile();
    if (stored) return stored;
  }
  let bundledHash = '';
  try {
    const auth = JSON.parse(fs.readFileSync(path.join(root, 'admin-auth.json'), 'utf8'));
    bundledHash = String(auth?.passwordHash || '').trim();
  } catch (_) {}
  const stableCandidate = [env.ADMIN_PASSWORD_HASH, env.SADA_ENCRYPTION_KEY, bundledHash]
    .map(value => String(value || '').trim()).find(value => value.length >= 32);
  if (stableCandidate) return crypto.createHash('sha512').update('SadaIraq|session-signing|v3|' + stableCandidate).digest('base64url');
  try {
    const account = parseServiceAccount({
      serviceAccountJson: env.FIREBASE_SERVICE_ACCOUNT_JSON || env.GOOGLE_SERVICE_ACCOUNT_JSON || '',
      serviceAccountBase64: env.FIREBASE_SERVICE_ACCOUNT_BASE64 || '',
      serviceAccountFile: env.FIREBASE_SERVICE_ACCOUNT_FILE || env.GOOGLE_APPLICATION_CREDENTIALS || ''
    });
    return crypto.createHmac('sha512', account.private_key)
      .update('SadaIraq|session-signing|v4|' + account.project_id + '|' + account.client_email)
      .digest('base64url');
  } catch (_) {}
  if (!insideVolume) {
    const legacy = readSessionFile();
    if (legacy) return legacy;
  }
  return '';
}

async function verifyPreviousServiceFirebaseReady(options = {}) {
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  const base = String(options.baseUrl || '').trim();
  if (typeof fetchImpl !== 'function' || !base) throw new Error('تعذر فحص جاهزية قاعدة الإصدار السابق قبل النشر.');
  const healthUrl = new URL('/healthz', base);
  const controller = new AbortController();
  const timeoutMs = Math.max(3000, Math.min(20000, Number(options.timeoutMs) || 10000));
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetchImpl(healthUrl, {
      method: 'GET',
      headers: { Accept: 'application/json', 'Cache-Control': 'no-cache' },
      signal: controller.signal,
      redirect: 'error'
    });
    const text = await response.text();
    let health = null;
    try { health = text ? JSON.parse(text) : null; } catch (_) { throw new Error('رد فحص صحة الإصدار السابق ليس JSON صالحاً.'); }
    const mirror = health?.firebaseMirror || {};
    const localDatabase = health?.localDatabase || {};
    const checks = {
      httpOk: response.ok,
      appReady: health?.appReady === true,
      firebaseInitialized: mirror.initialized === true,
      firebaseConnected: mirror.connected === true,
      pendingWrites: Number(mirror.pendingWrites),
      localDatabaseNodes: Number(localDatabase.nodeCount || 0)
    };
    if (!response.ok || !checks.appReady || !checks.firebaseInitialized || !checks.firebaseConnected || checks.pendingWrites !== 0 || checks.localDatabaseNodes < 1) {
      throw new Error('الإصدار السابق لم يثبت جاهزية Firebase ومزامنة كل الكتابات. فحوصات healthz: ' + JSON.stringify(checks));
    }
    return { ok: true, checks, buildId: String(health.buildId || ''), databaseHost: String(mirror.databaseHost || '') };
  } finally { clearTimeout(timer); }
}

async function verifyFirebaseAuthoritativeStore(options = {}) {
  const env = options.env || process.env;
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  if (typeof fetchImpl !== 'function') throw new Error('Fetch API غير متاحة لفحص Firebase قبل النشر.');
  const configuredUrl = String(env.FIREBASE_DATABASE_URL || env.SADA_FIREBASE_DATABASE_URL || '').trim();
  if (!configuredUrl) throw new Error('Firebase غير مربوط؛ لا يمكن تجاوز نسخة Telegram على قاعدة SQLite فقط.');
  const databaseUrl = normalizeDatabaseUrl(configuredUrl);
  const account = parseServiceAccount({
    serviceAccountJson: env.FIREBASE_SERVICE_ACCOUNT_JSON || env.GOOGLE_SERVICE_ACCOUNT_JSON || '',
    serviceAccountBase64: env.FIREBASE_SERVICE_ACCOUNT_BASE64 || '',
    serviceAccountFile: env.FIREBASE_SERVICE_ACCOUNT_FILE || env.GOOGLE_APPLICATION_CREDENTIALS || ''
  });
  const databaseHost = new URL(databaseUrl).hostname.toLowerCase();
  const firstHostLabel = databaseHost.split('.')[0];
  const databaseProjectHint = (databaseHost.endsWith('.firebaseio.com') || databaseHost.endsWith('.firebasedatabase.app'))
    ? firstHostLabel.replace(/-default-rtdb$/, '') : '';
  if (databaseProjectHint && databaseProjectHint !== String(account.project_id || '')) {
    throw new Error('مشروع FIREBASE_DATABASE_URL لا يطابق project_id في حساب الخدمة؛ أوقفنا تجاوز نسخة Telegram حتى لا نعتمد قاعدة مشروع آخر.');
  }
  let token = '';
  if (typeof options.getAccessToken === 'function') token = String(await options.getAccessToken(account) || '');
  else {
    const { GoogleAuth } = require('google-auth-library');
    const auth = new GoogleAuth({ credentials: account, scopes: ['https://www.googleapis.com/auth/firebase.database', 'https://www.googleapis.com/auth/userinfo.email', 'https://www.googleapis.com/auth/cloud-platform'] });
    const client = await auth.getClient();
    const result = await client.getAccessToken();
    token = typeof result === 'string' ? result : String(result?.token || '');
  }
  if (!token) throw new Error('تعذر الحصول على اعتماد Google لفحص Firebase.');
  const controller = new AbortController();
  const timeoutMs = Math.max(3000, Math.min(20000, Number(options.timeoutMs) || 12000));
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const response = await fetchImpl(databaseUrl + '/.json?shallow=true', {
      method: 'GET',
      headers: { Authorization: 'Bearer ' + token, Accept: 'application/json' },
      signal: controller.signal,
      redirect: 'error'
    });
    const text = await response.text();
    let root = null;
    try { root = text ? JSON.parse(text) : null; } catch (_) { throw new Error('رد Firebase قبل النشر ليس JSON صالحاً.'); }
    if (!response.ok) throw new Error('فشل فحص Firebase قبل النشر (HTTP ' + response.status + '): ' + String(root?.error || response.statusText || '').slice(0, 180));
    if (!root || typeof root !== 'object' || Array.isArray(root)) throw new Error('Firebase متصل لكنه لا يعيد بنية قاعدة بيانات قابلة للتحقق.');
    const expectedRoots = ['users', 'orders', 'services', 'categoryMeta', 'providerServices', 'adminFreeServices', 'manualServices', 'payments', 'balanceLedger', 'discountLedger', 'refunds', 'notifications', 'apiServices', 'chats', 'googleAccounts', 'customShop', 'transfers', 'freePointsLedger'];
    const presentRoots = expectedRoots.filter(key => Object.prototype.hasOwnProperty.call(root, key) && root[key] !== null && root[key] !== false);
    if (!presentRoots.length) throw new Error('Firebase متصل، لكن لم تظهر جذور بيانات صدى العراق الأساسية. أوقفنا النشر حتى لا نعتمد قاعدة فارغة أو مشروعاً خاطئاً.');
    return { ok: true, host: new URL(databaseUrl).host, projectId: account.project_id, presentRoots };
  } finally { clearTimeout(timer); }
}

async function runPredeployBackup(options = {}) {
  const env = options.env || process.env;
  const fetchImpl = options.fetchImpl || globalThis.fetch;
  const output = options.output || process.stdout;
  const errorOutput = options.errorOutput || process.stderr;
  const predeployStartedAt = Date.now();
  output.write('[PREDEPLOY_BACKUP_START] بدء فحص حماية البيانات قبل النشر.\n');
  let configuredBase = String(env.SADA_PREDEPLOY_BACKUP_URL || '').trim();
  const publicDomain = String(env.RAILWAY_PUBLIC_DOMAIN || '').trim();
  const privateDomain = String(env.RAILWAY_PRIVATE_DOMAIN || '').trim();
  if (!configuredBase && publicDomain) configuredBase = /^https?:\/\//i.test(publicDomain) ? publicDomain : 'https://' + publicDomain;
  if (!configuredBase && privateDomain) configuredBase = 'http://' + privateDomain + ':' + String(env.PORT || 3000);
  const secret = resolvePredeploySecret(env, options.root || __dirname);
  if (!configuredBase) throw new Error('تعذر تحديد عنوان الخدمة القديمة تلقائياً. اضبط SADA_PREDEPLOY_BACKUP_URL أو تأكد من وجود RAILWAY_PUBLIC_DOMAIN.');
  if (secret.length < 32) throw new Error('تعذر اشتقاق سر طلب النسخ من إعدادات الخادم الحالية. اضبط SESSION_SECRET أو SADA_PREDEPLOY_BACKUP_SECRET ثابتاً بطول 32 حرفاً.');
  let base;
  try { base = new URL(configuredBase); } catch (_) { throw new Error('رابط النسخ الاحتياطي ليس رابطاً صالحاً.'); }
  const privateRailwayHost = /\.railway\.internal$/i.test(base.hostname);
  const testLoopback = env.NODE_ENV === 'test' && ['127.0.0.1', 'localhost'].includes(base.hostname);
  if (base.protocol !== 'https:' && !(base.protocol === 'http:' && (privateRailwayHost || testLoopback))) throw new Error('رابط النسخ يجب أن يستخدم HTTPS، أو نطاق Railway الداخلي عبر HTTP.');
  const endpoint = new URL('/api/internal/predeploy/database-backup', base);
  const pkg = JSON.parse(fs.readFileSync(path.join(options.root || __dirname, 'package.json'), 'utf8'));
  const controller = new AbortController();
  const timeout = Number(env.SADA_PREDEPLOY_BACKUP_TIMEOUT_MS || 75000);
  const timer = setTimeout(() => controller.abort(), Math.max(15000, Math.min(120000, timeout)));
  try {
    const response = await fetchImpl(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-Sada-Predeploy-Secret': secret },
      body: JSON.stringify({ targetBuildId: String(pkg.buildId || '') }),
      signal: controller.signal,
      redirect: 'error'
    });
    const text = await response.text();
    let result = {};
    try { result = text ? JSON.parse(text) : {}; } catch (_) { result = { error: text.slice(0, 180) }; }
    if (!response.ok || result.ok !== true || !result.backup?.filename || !result.backup?.telegramMessageId || !result.backup?.telegramFileId) {
      const errorMessage = String(result.error || ('تعذر تأكيد استلام ملف قاعدة البيانات الفعلي قبل التحديث — HTTP ' + response.status));
      // When the optional Telegram backup path is unavailable (including a secret
      // mismatch between releases), require BOTH a healthy previous service with a
      // connected Firebase mirror and a fresh authenticated read of the authoritative
      // cloud database. Any failed health/sync/cloud check remains a deployment blocker.
      const telegramNotPaired = /إرسال النسخة إلى تيليجرام|إرسال نسخة قاعدة البيانات.*تيليجرام|اربط محادثتك الخاصة|private chat.*pair|telegram.*not configured/i.test(errorMessage);
      const signedEndpointUnavailable = response.status === 401;
      if (telegramNotPaired || signedEndpointUnavailable) {
        const previous = await verifyPreviousServiceFirebaseReady({ baseUrl: base.origin, fetchImpl, timeoutMs: Number(env.SADA_PREDEPLOY_OLD_HEALTH_TIMEOUT_MS) || 10000 });
        const cloud = await verifyFirebaseAuthoritativeStore({
          env,
          fetchImpl,
          getAccessToken: options.getAccessToken,
          timeoutMs: Number(env.SADA_PREDEPLOY_FIREBASE_VERIFY_TIMEOUT_MS) || 12000
        });
        output.write('[PREDEPLOY_BACKUP_SKIPPED_TELEGRAM_FIREBASE_VERIFIED] لم يُؤكد إرسال ZIP إلى Telegram؛ تحقّقنا من جاهزية Firebase في الإصدار السابق (اتصال فعلي و0 كتابات معلّقة) ثم قرأنا جذور البيانات مباشرةً من Firebase قبل السماح بالنشر.\n');
        output.write('[PREDEPLOY_PREVIOUS_RUNTIME] ' + JSON.stringify(previous.checks) + '\n');
        output.write('[PREDEPLOY_FIREBASE_ROOTS] ' + cloud.presentRoots.join(',') + '\n');
        output.write('[PREDEPLOY_FIREBASE_PROJECT] ' + cloud.projectId + ' @ ' + cloud.host + '\n');
        return { ok: true, skippedTelegram: true, durableStore: 'firebase-realtime-database', previous, cloud };
      }
      throw new Error(errorMessage || ('تعذر تأكيد النسخة الاحتياطية قبل التحديث — HTTP ' + response.status));
    }
    output.write('[PREDEPLOY_BACKUP_OK] تم إرسال النسخة السابقة إلى Telegram قبل تفعيل الإصدار الجديد.\n');
    output.write('File: ' + String(result.backup.filename) + '\n');
    output.write('Telegram message: ' + String(result.backup.telegramMessageId) + '\n');
    output.write('Telegram document: confirmed\n');
    output.write('Previous build: ' + String(result.previousBuildId || 'unknown') + '\n');
    output.write('Target build: ' + String(result.targetBuildId || pkg.buildId || 'unknown') + '\n');
    return result;
  } finally {
    clearTimeout(timer);
    output.write('[PREDEPLOY_BACKUP_DURATION_MS] ' + String(Date.now() - predeployStartedAt) + '\n');
  }
}
module.exports = { zipBuffer, collectDataFiles, makeZipArchive, resolvePredeploySecret, verifyPreviousServiceFirebaseReady, verifyFirebaseAuthoritativeStore, runPredeployBackup };
if(require.main===module&&process.argv.includes('--predeploy')){
  runPredeployBackup().catch(error=>{process.stderr.write('[PREDEPLOY_BACKUP_FAILED] '+String(error?.message||error)+'\n');process.exitCode=1;});
}
