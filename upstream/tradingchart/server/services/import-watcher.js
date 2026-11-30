import { watch } from 'fs';
import { promises as fs } from 'fs';
import { dirname, join, resolve } from 'path';
import { fileURLToPath } from 'url';
import { importCsvBuffer } from './csv-import.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

const IMPORT_DIR = resolve(__dirname, '../../import');
const PROCESSED_DIR = join(IMPORT_DIR, 'processed');
const FAILED_DIR = join(IMPORT_DIR, 'failed');

const scheduledImports = new Map();
const activeImports = new Set();

export async function startImportWatcher() {
  await ensureImportDirectories();
  await scanImportDirectory();

  watch(IMPORT_DIR, (eventType, filename) => {
    if (!filename || !filename.toLowerCase().endsWith('.csv')) return;
    scheduleImport(join(IMPORT_DIR, filename), eventType === 'rename' ? 1200 : 2000);
  }).on('error', (error) => {
    console.error('Import watcher error:', error);
  });

  setInterval(() => {
    scanImportDirectory().catch((error) => {
      console.error('Import directory scan error:', error);
    });
  }, 30000).unref();

  console.log(`Watching import folder: ${IMPORT_DIR}`);
}

async function ensureImportDirectories() {
  await Promise.all([
    fs.mkdir(IMPORT_DIR, { recursive: true }),
    fs.mkdir(PROCESSED_DIR, { recursive: true }),
    fs.mkdir(FAILED_DIR, { recursive: true }),
  ]);
}

async function scanImportDirectory() {
  const entries = await fs.readdir(IMPORT_DIR, { withFileTypes: true });
  for (const entry of entries) {
    if (!entry.isFile() || !entry.name.toLowerCase().endsWith('.csv')) continue;
    scheduleImport(join(IMPORT_DIR, entry.name), 500);
  }
}

function scheduleImport(filePath, delayMs) {
  const existingTimer = scheduledImports.get(filePath);
  if (existingTimer) clearTimeout(existingTimer);

  const timer = setTimeout(async () => {
    scheduledImports.delete(filePath);
    await processImportFile(filePath);
  }, delayMs);

  scheduledImports.set(filePath, timer);
}

async function processImportFile(filePath) {
  if (activeImports.has(filePath)) return;
  activeImports.add(filePath);

  try {
    const isStable = await waitForStableFile(filePath);
    if (!isStable) return;

    const buffer = await fs.readFile(filePath);
    const result = await importCsvBuffer({
      buffer,
      filename: filePath,
    });

    const destination = await uniqueDestinationPath(PROCESSED_DIR, filePath);
    await fs.rename(filePath, destination);

    console.log(
      `Auto-imported ${result.totalRecords} bars for ${result.instrument} from ${destination}`
    );
  } catch (error) {
    console.error(`Auto-import failed for ${filePath}:`, error.message);

    try {
      const destination = await uniqueDestinationPath(FAILED_DIR, filePath);
      await fs.rename(filePath, destination);
      await fs.writeFile(`${destination}.error.txt`, `${error.message}\n`, 'utf-8');
    } catch (moveError) {
      if (moveError.code !== 'ENOENT') {
        console.error(`Failed to move errored import ${filePath}:`, moveError.message);
      }
    }
  } finally {
    activeImports.delete(filePath);
  }
}

async function waitForStableFile(filePath) {
  let lastSize = -1;
  let stableChecks = 0;

  for (let attempt = 0; attempt < 12; attempt += 1) {
    try {
      const stats = await fs.stat(filePath);
      if (!stats.isFile()) return false;

      if (stats.size > 0 && stats.size === lastSize) {
        stableChecks += 1;
      } else {
        stableChecks = 0;
      }

      if (stableChecks >= 2) return true;
      lastSize = stats.size;
    } catch (error) {
      if (error.code === 'ENOENT') return false;
      throw error;
    }

    await delay(500);
  }

  return false;
}

async function uniqueDestinationPath(targetDir, originalFilePath) {
  const originalName = originalFilePath.split('/').pop();
  const dotIndex = originalName.lastIndexOf('.');
  const stem = dotIndex >= 0 ? originalName.slice(0, dotIndex) : originalName;
  const ext = dotIndex >= 0 ? originalName.slice(dotIndex) : '';

  for (let index = 0; index < 1000; index += 1) {
    const suffix = index === 0 ? '' : `-${index}`;
    const candidate = join(targetDir, `${stem}${suffix}${ext}`);
    try {
      await fs.access(candidate);
    } catch (error) {
      if (error.code === 'ENOENT') return candidate;
      throw error;
    }
  }

  throw new Error(`Could not allocate destination path for ${originalName}`);
}

function delay(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

export { IMPORT_DIR, PROCESSED_DIR, FAILED_DIR };
