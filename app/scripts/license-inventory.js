#!/usr/bin/env node
/**
 * Third-party licence inventory for the Android release (Prompt 15). Node standard library only.
 *
 *   node scripts/license-inventory.js --sourcemap <release bundle .map> \
 *     --gradle-deps <output of :app:dependencies --configuration releaseRuntimeClasspath> \
 *     [--gradle-home ~/.gradle] [--json out.json] [--markdown out.md]
 *
 * JS: exactly the npm packages whose modules are in the release bundle (from its source map),
 * with the licence declared in each package.json.
 * Android: the resolved release runtime classpath, with the licence declared in each POM (parent
 * POMs followed). Native code built from npm packages (for example SQLCipher in op-sqlite) is
 * not listed here; it is reviewed by hand in docs/legal/third-party-licenses.md.
 *
 * Prints a Markdown table; exits 1 if any licence is unknown or outside the reviewed allow-list.
 */

'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');

const ALLOWED = [
  'MIT',
  'ISC',
  'Apache-2.0',
  'BSD-2-Clause',
  'BSD-3-Clause',
  '0BSD',
  '(MIT OR Apache-2.0)',
  'MIT OR Apache-2.0',
];

/**
 * Components whose declared licence metadata was reviewed by hand and found inaccurate.
 * Each entry needs a reason; the declared value is still printed next to the reviewed one.
 */
const REVIEWED = {
  'io.github.ronickg:openssl@3.6.2-3': {
    license: 'Apache-2.0',
    reason:
      'OpenSSL 3.0 and later are licensed under Apache-2.0; the POM still names the pre-3.0 dual OpenSSL/SSLeay licence',
  },
};

/** POM licence names mapped to SPDX identifiers. */
const POM_LICENSES = [
  [/apache.*2/i, 'Apache-2.0'],
  [/^mit\b|the mit license|mit license/i, 'MIT'],
  [/bsd.*3|new bsd|revised bsd|3-clause/i, 'BSD-3-Clause'],
  [/bsd.*2|simplified bsd|2-clause/i, 'BSD-2-Clause'],
  [/^bsd$|bsd license/i, 'BSD-3-Clause'],
];

function args() {
  const out = {};
  const argv = process.argv.slice(2);
  for (let i = 0; i < argv.length; i += 2) {
    out[argv[i].replace(/^--/, '')] = argv[i + 1];
  }
  return out;
}

function jsPackages(mapFile, appDir) {
  const map = JSON.parse(fs.readFileSync(mapFile, 'utf8'));
  const sources = map.sections
    ? map.sections.flatMap(s => s.map.sources)
    : map.sources;
  const names = new Set();
  for (const raw of sources) {
    const s = raw.split(path.sep).join('/').replace(/\\/g, '/');
    const i = s.lastIndexOf('node_modules/');
    if (i < 0) {
      continue;
    }
    const parts = s.slice(i + 'node_modules/'.length).split('/');
    names.add(parts[0].startsWith('@') ? `${parts[0]}/${parts[1]}` : parts[0]);
  }
  return [...names].sort().map(name => {
    const pj = JSON.parse(
      fs.readFileSync(
        path.join(appDir, 'node_modules', name, 'package.json'),
        'utf8',
      ),
    );
    const license =
      pj.license ||
      (pj.licenses || []).map(l => l.type || l).join(' OR ') ||
      'UNKNOWN';
    return { kind: 'npm', name, version: pj.version, license };
  });
}

function readText(file) {
  // Accept UTF-16 output too (Windows PowerShell 5 redirection writes UTF-16 LE).
  const buf = fs.readFileSync(file);
  if (buf[0] === 0xff && buf[1] === 0xfe) {
    return buf.toString('utf16le').slice(1);
  }
  return buf.toString('utf8');
}

function gradleCoordinates(depsFile) {
  const coords = new Set();
  for (const line of readText(depsFile).split(/\r?\n/)) {
    const m =
      /[+\\]--- ([^\s:]+):([^\s:]+)(?::([^\s]+))?(?: -> ([^\s]+))?/.exec(line);
    if (!m || m[1] === 'project') {
      continue;
    }
    if (m[4] && m[4].includes(':')) {
      // Module substitution, for example react-native:+ -> com.facebook.react:react-android:X.
      const [group, name, version] = m[4].split(':');
      coords.add(`${group}:${name}:${version.replace(/[()*c]+$/, '').trim()}`);
      continue;
    }
    const version = (m[4] || m[3] || '').replace(/[()*c]+$/, '').trim();
    if (version) {
      coords.add(`${m[1]}:${m[2]}:${version}`);
    }
  }
  return [...coords].sort();
}

function findPom(gradleHome, group, name, version) {
  const dir = path.join(
    gradleHome,
    'caches',
    'modules-2',
    'files-2.1',
    group,
    name,
    version,
  );
  if (!fs.existsSync(dir)) {
    return null;
  }
  for (const hash of fs.readdirSync(dir)) {
    const pom = path.join(dir, hash, `${name}-${version}.pom`);
    if (fs.existsSync(pom)) {
      return fs.readFileSync(pom, 'utf8');
    }
  }
  return null;
}

function tag(xml, name) {
  const m = new RegExp(`<${name}>\\s*([^<]*?)\\s*</${name}>`).exec(xml);
  return m ? m[1] : null;
}

function pomLicense(gradleHome, group, name, version, depth = 0) {
  const pom = findPom(gradleHome, group, name, version);
  if (!pom) {
    return 'UNKNOWN (POM not in the Gradle cache)';
  }
  const block = /<licenses>([\s\S]*?)<\/licenses>/.exec(pom);
  if (block) {
    const names = [...block[1].matchAll(/<name>\s*([^<]*?)\s*<\/name>/g)].map(
      m => m[1],
    );
    const spdx = names.map(n => {
      const hit = POM_LICENSES.find(([re]) => re.test(n));
      return hit ? hit[1] : `UNMAPPED (${n})`;
    });
    if (spdx.length) {
      return [...new Set(spdx)].join(' AND ');
    }
  }
  const parent = /<parent>([\s\S]*?)<\/parent>/.exec(pom);
  if (parent && depth < 5) {
    return pomLicense(
      gradleHome,
      tag(parent[1], 'groupId'),
      tag(parent[1], 'artifactId'),
      tag(parent[1], 'version'),
      depth + 1,
    );
  }
  return 'UNKNOWN (no licence in the POM)';
}

function main() {
  const a = args();
  const appDir = path.resolve(__dirname, '..');
  const gradleHome =
    a['gradle-home'] ||
    process.env.GRADLE_USER_HOME ||
    path.join(os.homedir(), '.gradle');
  const rows = jsPackages(a.sourcemap, appDir);
  for (const c of gradleCoordinates(a['gradle-deps'])) {
    const [group, name, version] = c.split(':');
    rows.push({
      kind: 'maven',
      name: `${group}:${name}`,
      version,
      license: pomLicense(gradleHome, group, name, version),
    });
  }
  for (const r of rows) {
    const review = REVIEWED[`${r.name}@${r.version}`];
    if (review) {
      r.declared = r.license;
      r.license = review.license;
      r.reviewNote = review.reason;
    }
  }
  const flagged = rows.filter(r => !ALLOWED.includes(r.license));
  const lines = [
    '| Kind | Component | Version | Licence |',
    '|---|---|---|---|',
  ];
  for (const r of rows) {
    const note = r.reviewNote
      ? ` (reviewed; declared: ${r.declared}. ${r.reviewNote})`
      : '';
    lines.push(
      `| ${r.kind} | ${r.name} | ${r.version} | ${r.license}${note} |`,
    );
  }
  if (a.markdown) {
    fs.writeFileSync(a.markdown, lines.join('\n') + '\n', 'utf8');
  } else {
    console.log(lines.join('\n'));
  }
  const counts = {};
  for (const r of rows) {
    counts[r.license] = (counts[r.license] || 0) + 1;
  }
  console.error(
    `${rows.length} components; by licence: ${JSON.stringify(counts)}`,
  );
  if (flagged.length) {
    console.error(
      `NEEDS REVIEW: ${flagged
        .map(r => `${r.name}@${r.version} (${r.license})`)
        .join('; ')}`,
    );
  }
  if (a.json) {
    fs.writeFileSync(a.json, JSON.stringify(rows, null, 1));
  }
  process.exitCode = flagged.length ? 1 : 0;
}

main();
