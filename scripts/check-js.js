import { existsSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));

function collectJavaScript(directory) {
  const absoluteDirectory = join(root, directory);
  if (!existsSync(absoluteDirectory)) return [];
  return readdirSync(absoluteDirectory, { withFileTypes: true })
    .flatMap((entry) => {
      const relativePath = join(directory, entry.name);
      if (entry.isDirectory()) return collectJavaScript(relativePath);
      return entry.isFile() && entry.name.endsWith('.js') ? [relativePath] : [];
    });
}

const files = [
  'server.js',
  'frontend/sw.js',
  ...collectJavaScript('frontend/js'),
].sort();

let failed = false;
for (const file of files) {
  const result = spawnSync(process.execPath, ['--check', file], {
    cwd: root,
    stdio: 'inherit',
  });
  if (result.status !== 0) failed = true;
}

if (failed) process.exit(1);
console.log(`Vérification syntaxique JS : ${files.length} fichiers OK.`);
