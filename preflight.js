#!/usr/bin/env node
'use strict';

const fs = require('node:fs');
const path = require('node:path');

const root = __dirname;
const localTestMode = process.env.NODE_ENV === 'test' && process.env.SADA_ALLOW_OLDER_NODE_FOR_TESTS === '1';
const fail = (message) => {
  console.error(`[BUILD_PREFLIGHT_FAILED] ${message}`);
  process.exitCode = 1;
};
const readText = (name) => fs.readFileSync(path.join(root, name), 'utf8');
const readJson = (name) => JSON.parse(readText(name));

const required = [
  'server.js', 'local-rtdb.js', 'database-backup.js', 'restore-database-backup.js',
  'firebase-rtdb-mirror.js', 'index.html', 'package.json', 'config.json', 'railway.json',
  'BUILD_ID.txt', 'version.txt', 'api-addon.js', 'provider-network-security.js',
  'telegram-bot-polling.js', 'catalog-backup.js', 'service-catalog-identity.js',
  'translation-providers.js', 'bundled-assets.json', 'preflight.js'
];
const missing = required.filter((name) => {
  try { return !fs.statSync(path.join(root, name)).isFile(); }
  catch { return true; }
});
if (missing.length) {
  fail(`Missing required runtime files in the GitHub deployment source: ${missing.join(', ')}. Upload/commit the complete project runtime files; the tests/ folder is not required for Railway image build.`);
  process.exit(1);
}

const pkg = readJson('package.json');
const config = readJson('config.json');
const railway = readJson('railway.json');
const server = readText('server.js');
const html = readText('index.html');
const addon = readText('api-addon.js');

const buildCommand = String(pkg.scripts?.build || '');
const testCommand = String(pkg.scripts?.test || '');
const runtimeCheck = String(pkg.scripts?.['check:runtime'] || '');
if (buildCommand !== 'npm run preflight && npm run check:runtime' ||
    testCommand !== 'npm run build && npm run test:boot' ||
    !runtimeCheck.includes('node --check server.js') ||
    !runtimeCheck.includes('node --check local-rtdb.js')) {
  fail('Build/test separation mismatch: Railway build must validate runtime files only; full regression suite belongs to npm test.');
  process.exit(1);
}

const node = process.versions.node.split('.').map(Number);
const nodeOk = node[0] === 22 && (node[1] > 23 || (node[1] === 23 && node[2] >= 0));
if (!nodeOk && !localTestMode) {
  fail(`Railway production build requires Node.js >=22.23.0 and <23; found ${process.versions.node}`);
  process.exit(1);
}
if (!nodeOk && localTestMode) {
  console.warn(`[BUILD_PREFLIGHT_LOCAL_OVERRIDE] Node ${process.versions.node} is below the Railway production minimum; this exception is test-only.`);
}

const version = String(pkg.version || '').split('.').slice(0, 2).join('.');
const buildId = String(pkg.buildId || '').trim();
if (!version || version !== String(config.version || '') || readText('version.txt').trim() !== version) {
  fail('Release version mismatch between package.json, config.json, and version.txt');
  process.exit(1);
}
if (!buildId || buildId !== String(config.buildId || '') || buildId !== readText('BUILD_ID.txt').trim() || !server.includes(`const BUILD_ID = '${buildId}'`)) {
  fail('Release build ID mismatch between package.json, config.json, BUILD_ID.txt, and server.js');
  process.exit(1);
}
if (!html.includes(`name="sada-version" content="${version}"`) || !html.includes(`name="sada-build-id" content="${buildId}"`)) {
  fail('HTML release metadata does not match package metadata');
  process.exit(1);
}

const deferredScripts = (html.match(/<script\b[^>]*type="application\/x-sada-deferred-runtime"/gi) || []).length;
const earlyShellAt = html.indexOf('SADA_R2731_EARLY_LOGIN_SHELL');
const statsAt = html.indexOf('<section class="site-stats"');
const bootstrapAt = html.indexOf('<script id="sada-r2174-deferred-runtime-bootstrap"');
const bootstrap = html.slice(bootstrapAt);
const startupOk = deferredScripts === 129 &&
  html.includes('SADA_R2174_DEFERRED_RUNTIME_BOOTSTRAP') &&
  earlyShellAt >= 0 && statsAt >= earlyShellAt &&
  html.includes('LOGIN_INTERFACE_SCRIPT_WATERMARK=43') &&
  html.includes('SADA_NOTIFICATION_NAV_PENDING__') &&
  bootstrap.includes('const RUNTIME_BATCH_SIZE=1') &&
  bootstrap.includes('function scheduleRuntimeSlice(') &&
  bootstrap.includes('RUNTIME_INPUT_COOLDOWN_MS=500') &&
  bootstrap.includes('RUNTIME_MIN_IDLE_BUDGET_MS=24') &&
  bootstrap.includes('window.requestIdleCallback(run)') &&
  bootstrap.includes('let runtimeLastActivityAt=0') &&
  bootstrap.includes('idleBudget<RUNTIME_MIN_IDLE_BUDGET_MS') &&
  bootstrap.includes('quietFor<RUNTIME_INPUT_COOLDOWN_MS') &&
  bootstrap.includes('function userIsEditingOrSubmitting()') &&
  bootstrap.includes('active.isContentEditable===true') &&
  bootstrap.includes('#auth-page button:disabled,button[data-auth-busy=\"1\"],button[data-sada-busy=\"1\"],button[aria-busy=\"true\"]') &&
  !bootstrap.includes('RUNTIME_FORCE_IDLE_AFTER_MS') &&
  !bootstrap.includes('setTimeout(runBatch,0)');
if (!startupOk) {
  fail(`Early-login/deferred-runtime regression: expected 129 deferred scripts, final theme and bounded interaction scheduling (found ${deferredScripts})`);
  process.exit(1);
}

if (!addon.includes(`version:'${version}'`) || !addon.includes(`buildId:'${buildId}'`)) {
  fail('API add-on release metadata mismatch');
  process.exit(1);
}

const deploy = railway.deploy || {};
if (railway.build?.builder !== 'RAILPACK' || railway.build?.buildCommand !== 'npm run build' ||
    deploy.startCommand !== 'npm start' || deploy.healthcheckPath !== '/readyz' ||
    !Array.isArray(deploy.preDeployCommand) || deploy.preDeployCommand[0] !== 'npm run backup:before-deploy') {
  fail('Railway configuration mismatch (builder/build/start/readiness/mandatory backup)');
  process.exit(1);
}

// Do not require ADMIN_EMAIL/ADMIN_PASSWORD or admin-auth.json during the image build.
// This project can keep its existing admin verifier in persistent SQLite settings, and
// build-time environments intentionally must not receive production credentials.
console.log('[BUILD_PREFLIGHT_AUTH] Runtime-managed authentication accepted; no admin secrets are required in the build container.');
console.log(`[BUILD_PREFLIGHT_OK] ${version} ${buildId}; required files, runtime version, metadata, early-login shell, and Railway deployment policy verified.`);
