'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { spawnSync } = require('node:child_process');

const root = __dirname;
const requiredFiles = [
  'build-preflight.js',
  'Dockerfile',
  '.dockerignore',
  'server.js',
  'local-rtdb.js',
  'database-backup.js',
  'restore-database-backup.js',
  'index.html',
  'package.json',
  'package-lock.json',
  'config.json',
  'railway.json',
  'BUILD_ID.txt',
  'version.txt',
  '.node-version',
  '.nvmrc',
  'Procfile',
  'api-addon.js',
  'provider-network-security.js',
  'telegram-bot-polling.js',
  'catalog-backup.js',
  'catalog-translation-prewarm.js',
  'translation-providers.js',
  'translation-service.js',
  'translation-store.js',
  'bundled-assets.json',
  'admin-auth.json',
  'translation-engine/Dockerfile',
  'translation-engine/app.py',
  'translation-engine/install_models.py',
  'translation-engine/smoke_test.py',
  'translation-engine/requirements.txt',
];

const problems = [];
const missingFiles = requiredFiles.filter((relativePath) => {
  try {
    return !fs.statSync(path.join(root, relativePath)).isFile();
  } catch {
    return true;
  }
});

if (missingFiles.length) {
  problems.push(
    `Missing ${missingFiles.length} required file(s) under project root ${root}:\n` +
      missingFiles.map((relativePath) => `  - ${relativePath}`).join('\n') +
      '\nUpload the complete project contents to the Railway source root; do not upload only selected files or leave them inside an extra project/ directory.',
  );
}

function readJson(relativePath) {
  try {
    return JSON.parse(fs.readFileSync(path.join(root, relativePath), 'utf8'));
  } catch (error) {
    problems.push(`Invalid or unreadable JSON file ${relativePath}: ${error.message}`);
    return null;
  }
}

const pkg = readJson('package.json');
const config = readJson('config.json');
const railway = readJson('railway.json');

if (pkg && config) {
  const releaseVersion = String(pkg.version || '').split('.').slice(0, 2).join('.');
  const configuredVersion = String(config.version || '');
  const fileVersion = fs.existsSync(path.join(root, 'version.txt'))
    ? fs.readFileSync(path.join(root, 'version.txt'), 'utf8').trim()
    : '';
  if (!releaseVersion || releaseVersion !== configuredVersion || fileVersion !== releaseVersion) {
    problems.push(`Release version mismatch: package=${releaseVersion}, config=${configuredVersion}, version.txt=${fileVersion}`);
  }

  const buildId = String(pkg.buildId || '').trim();
  const configBuildId = String(config.buildId || '').trim();
  const serverSource = fs.existsSync(path.join(root, 'server.js'))
    ? fs.readFileSync(path.join(root, 'server.js'), 'utf8')
    : '';
  if (!serverSource.includes(`const BUILD_ID = '${buildId}'`)) {
    problems.push('server.js build ID does not match package.json.');
  }
  const fileBuildId = fs.existsSync(path.join(root, 'BUILD_ID.txt'))
    ? fs.readFileSync(path.join(root, 'BUILD_ID.txt'), 'utf8').trim()
    : '';
  if (!buildId || buildId !== configBuildId || buildId !== fileBuildId) {
    problems.push('Release buildId mismatch between package.json, config.json, and BUILD_ID.txt.');
  }

  if (pkg.engines?.node !== '22.23.0') {
    problems.push(`package.json engines.node must stay pinned to Railway Node 22.23.0 (found ${String(pkg.engines?.node)}).`);
  }
  for (const pinFile of ['.node-version', '.nvmrc']) {
    if (fs.existsSync(path.join(root, pinFile))) {
      const pin = fs.readFileSync(path.join(root, pinFile), 'utf8').trim();
      if (pin !== '22.23.0') problems.push(`${pinFile} must contain 22.23.0 (found ${pin}).`);
    }
  }
}

if (railway) {
  const dockerfile = fs.existsSync(path.join(root, 'Dockerfile'))
    ? fs.readFileSync(path.join(root, 'Dockerfile'), 'utf8')
    : '';
  if (!dockerfile.includes('FROM node:22.23.0-bookworm-slim') ||
      !dockerfile.includes('RUN npm ci --omit=dev --no-audit --no-fund') ||
      !dockerfile.includes('RUN npm run build') ||
      !dockerfile.includes('CMD [\"npm\", \"start\"]')) {
    problems.push('Root Dockerfile must pin Node 22.23.0, install from lockfile, run the production build, and start npm.');
  }
  if (
    railway.build?.builder !== 'DOCKERFILE' ||
    railway.build?.dockerfilePath !== 'Dockerfile' ||
    railway.deploy?.startCommand !== 'npm start' ||
    railway.deploy?.healthcheckPath !== '/healthz' ||
    !Array.isArray(railway.deploy?.preDeployCommand) ||
    railway.deploy.preDeployCommand[0] !== 'npm run backup:before-deploy'
  ) {
    problems.push('railway.json must select the root Dockerfile builder, npm start, /healthz, and the mandatory pre-deploy backup.');
  }
}

if (pkg) {
  const lockPath = path.join(root, 'package-lock.json');
  if (fs.existsSync(lockPath)) {
    const lock = readJson('package-lock.json');
    if (lock && (lock.name !== pkg.name || lock.version !== pkg.version || lock.lockfileVersion < 1)) {
      problems.push('package-lock.json root metadata does not match package.json or has an unsupported lockfile version.');
    }
  }
}

const nodeParts = process.versions.node.split('.').map(Number);
const isSupportedNode = nodeParts[0] === 22 && (nodeParts[1] > 23 || (nodeParts[1] === 23 && nodeParts[2] >= 0));
const allowOlderNodeForLocalTests = process.env.SADA_ALLOW_OLDER_NODE_FOR_TESTS === '1';
if (!isSupportedNode && !allowOlderNodeForLocalTests) {
  problems.push(`Unsupported Node.js ${process.versions.node}; Railway build requires Node.js >=22.23.0 and <23.`);
} else if (!isSupportedNode && allowOlderNodeForLocalTests) {
  console.warn(`LOCAL TEST OVERRIDE: Node.js ${process.versions.node} is below the Railway production minimum; the Dockerfile pins production to 22.23.0.`);
}

if (fs.existsSync(path.join(root, 'index.html'))) {
  const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
  const releaseVersion = pkg ? String(pkg.version || '').split('.').slice(0, 2).join('.') : '';
  const buildId = pkg ? String(pkg.buildId || '').trim() : '';
  if (!html.includes(`name="sada-version" content="${releaseVersion}"`)) {
    problems.push('index.html release version metadata does not match package.json.');
  }
  if (!html.includes(`name="sada-build-id" content="${buildId}"`)) {
    problems.push('index.html build ID metadata does not match package.json.');
  }
  const deferredScripts = (html.match(/<script\b[^>]*type="application\/x-sada-deferred-runtime"/gi) || []).length;
  if (deferredScripts !== 129 || !html.includes('SADA_R2174_DEFERRED_RUNTIME_BOOTSTRAP')) {
    problems.push(`Deferred startup runtime is incomplete (found ${deferredScripts} deferred scripts; expected 129).`);
  }
}

if (pkg && fs.existsSync(path.join(root, 'api-addon.js'))) {
  const addon = fs.readFileSync(path.join(root, 'api-addon.js'), 'utf8');
  const releaseVersion = String(pkg.version || '').split('.').slice(0, 2).join('.');
  const buildId = String(pkg.buildId || '').trim();
  if (!addon.includes(`version:'${releaseVersion}'`) || !addon.includes(`buildId:'${buildId}'`)) {
    problems.push('API addon release metadata does not match package.json.');
  }
}

const syntaxFiles = [
  'build-preflight.js',
  'server.js',
  'local-rtdb.js',
  'database-backup.js',
  'restore-database-backup.js',
  'translation-providers.js',
  'translation-service.js',
  'translation-store.js',
  'catalog-translation-prewarm.js',
  'service-catalog-identity.js',
  'catalog-backup.js',
  'provider-network-security.js',
  'telegram-bot-polling.js',
  'api-addon.js',
];
for (const relativePath of syntaxFiles) {
  if (!fs.existsSync(path.join(root, relativePath))) continue;
  const result = spawnSync(process.execPath, ['--check', path.join(root, relativePath)], {
    cwd: root,
    encoding: 'utf8',
  });
  if (result.status !== 0) {
    problems.push(`JavaScript syntax check failed for ${relativePath}:\n${result.stderr || result.stdout || `exit ${result.status}`}`);
  }
}

if (problems.length) {
  console.error(`BUILD PREFLIGHT FAILED (${problems.length} issue(s))`);
  for (const problem of problems) console.error(`\n${problem}`);
  process.exit(1);
}

console.log(`PASS: ${requiredFiles.length} required project files, Dockerfile deployment, package lock, Node ${process.versions.node}, release metadata, Railway settings, and production JavaScript syntax verified.`);
console.log('Railway builder: Dockerfile (node:22.23.0-bookworm-slim); Dockerfile runs npm ci and npm run build; Railway start command: npm start.');
