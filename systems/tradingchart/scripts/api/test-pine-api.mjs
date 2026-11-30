#!/usr/bin/env node
import { readFileSync } from 'fs';

const DEFAULT_BASE_URL = 'http://localhost:3000';

async function main() {
  const args = parseArgs(process.argv.slice(2));

  if (args.help || process.argv.length <= 2) {
    printUsage();
    return;
  }

  if (args.listInstruments) {
    await listInstruments(args.baseUrl);
    return;
  }

  if (args.rangeInstrument) {
    await showRange(args.baseUrl, args.rangeInstrument);
    return;
  }

  if (!args.instrument) {
    throw new Error('--instrument is required when executing a Pine script');
  }

  if (!args.file && !args.code) {
    throw new Error('Provide Pine code with --file <path> or --code "<pine>"');
  }

  const payload = buildExecutePayload(args);
  const result = await requestJson(`${args.baseUrl}/api/pine/execute`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(payload),
  });

  if (args.json) {
    console.log(JSON.stringify(result, null, 2));
    return;
  }

  printExecuteSummary(result);
}

function parseArgs(argv) {
  const args = {
    baseUrl: DEFAULT_BASE_URL,
    inputPairs: [],
  };

  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];

    switch (arg) {
      case '--help':
      case '-h':
        args.help = true;
        break;
      case '--base-url':
        args.baseUrl = requireValue(argv, ++i, arg);
        break;
      case '--list-instruments':
        args.listInstruments = true;
        break;
      case '--range':
        args.rangeInstrument = requireValue(argv, ++i, arg).toUpperCase();
        break;
      case '--instrument':
        args.instrument = requireValue(argv, ++i, arg).toUpperCase();
        break;
      case '--timeframe':
        args.timeframe = requireValue(argv, ++i, arg);
        break;
      case '--from':
        args.from = requireValue(argv, ++i, arg);
        break;
      case '--to':
        args.to = requireValue(argv, ++i, arg);
        break;
      case '--file':
        args.file = requireValue(argv, ++i, arg);
        break;
      case '--code':
        args.code = requireValue(argv, ++i, arg);
        break;
      case '--input':
        args.inputPairs.push(requireValue(argv, ++i, arg));
        break;
      case '--max-bars':
        args.maxBars = parsePositiveNumber(requireValue(argv, ++i, arg), arg);
        break;
      case '--max-logs':
        args.maxLogs = parsePositiveNumber(requireValue(argv, ++i, arg), arg);
        break;
      case '--json':
        args.json = true;
        break;
      default:
        throw new Error(`Unknown argument: ${arg}`);
    }
  }

  return args;
}

function requireValue(argv, index, flag) {
  if (index >= argv.length) {
    throw new Error(`Missing value for ${flag}`);
  }
  return argv[index];
}

function parsePositiveNumber(value, flag) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) {
    throw new Error(`${flag} must be a positive number`);
  }
  return num;
}

function buildExecutePayload(args) {
  const options = {};
  if (args.maxBars) options.maxBars = args.maxBars;
  if (args.maxLogs) options.maxLogs = args.maxLogs;

  return {
    code: args.code ?? readFileSync(args.file, 'utf-8'),
    instrument: args.instrument,
    timeframe: args.timeframe ?? '1m',
    from: args.from ?? null,
    to: args.to ?? null,
    inputs: parseInputs(args.inputPairs),
    options,
  };
}

function parseInputs(pairs) {
  const inputs = {};

  for (const pair of pairs) {
    const eqIndex = pair.indexOf('=');
    if (eqIndex === -1) {
      throw new Error(`Invalid --input value "${pair}". Use Name=Value.`);
    }

    const name = pair.slice(0, eqIndex).trim();
    const rawValue = pair.slice(eqIndex + 1).trim();
    if (!name) {
      throw new Error(`Invalid --input value "${pair}". Input name is empty.`);
    }

    inputs[name] = coerceValue(rawValue);
  }

  return inputs;
}

function coerceValue(value) {
  if (value === 'true') return true;
  if (value === 'false') return false;
  if (value === 'null') return null;
  if (value !== '' && !Number.isNaN(Number(value))) return Number(value);
  return value;
}

async function listInstruments(baseUrl) {
  const instruments = await requestJson(`${baseUrl}/api/ohlc`);
  if (!Array.isArray(instruments) || instruments.length === 0) {
    console.log('No instruments found.');
    return;
  }

  console.log(`Found ${instruments.length} instrument(s):`);
  for (const instrument of instruments) {
    const name = instrument.name ? ` - ${instrument.name}` : '';
    console.log(`${instrument.symbol}${name}`);
  }
}

async function showRange(baseUrl, instrument) {
  const range = await requestJson(`${baseUrl}/api/ohlc/${encodeURIComponent(instrument)}/range`);
  console.log(JSON.stringify(range, null, 2));
}

async function requestJson(url, init) {
  const response = await fetch(url, init);
  const text = await response.text();
  const data = text ? safeJsonParse(text) : null;

  if (!response.ok) {
    const message = data?.error || `${response.status} ${response.statusText}`;
    throw new Error(message);
  }

  return data;
}

function safeJsonParse(text) {
  try {
    return JSON.parse(text);
  } catch (err) {
    throw new Error(`Expected JSON response but received: ${text.slice(0, 200)}`);
  }
}

function printExecuteSummary(result) {
  console.log('Execution succeeded');
  console.log(`Instrument     : ${result.instrument}`);
  console.log(`Timeframe      : ${result.timeframe}`);
  console.log(`Requested range: ${formatRange(result.requestedRange)}`);
  console.log(`Data range     : ${formatRange(result.dataRange)}`);
  console.log(`Bars           : ${result.bars}`);
  console.log(`Execution time : ${result.executionTime}`);

  if (result.performance) {
    console.log(`Trades         : ${result.performance.totalTrades}`);
    console.log(`Net profit     : ${formatNumber(result.performance.netProfit)}`);
    console.log(`Profit factor  : ${formatNumber(result.performance.profitFactor, 3)}`);
    console.log(`Win rate       : ${formatNumber(result.performance.winRate, 1)}%`);
  }

  if (Array.isArray(result.logs)) {
    console.log(`Logs           : ${result.logs.length}`);
  }
  if (Array.isArray(result.executions)) {
    console.log(`Executions     : ${result.executions.length}`);
  }
  if (Array.isArray(result.markers)) {
    console.log(`Markers        : ${result.markers.length}`);
  }
}

function formatRange(range) {
  if (!range) return 'n/a';
  return `${range.from || 'null'} -> ${range.to || 'null'}`;
}

function formatNumber(value, decimals = 2) {
  if (value === null || value === undefined) return 'n/a';
  if (!Number.isFinite(Number(value))) return String(value);
  return Number(value).toFixed(decimals);
}

function printUsage() {
  console.log(`Usage:
  node scripts/api/test-pine-api.mjs --list-instruments
  node scripts/api/test-pine-api.mjs --range BTCUSD
  node scripts/api/test-pine-api.mjs --instrument BTCUSD --from 2025-03-01T00:00:00Z --to 2025-03-01T04:58:00Z --file ./scripts/debug/debug-test.pine

Options:
  --base-url <url>       API base URL (default: ${DEFAULT_BASE_URL})
  --instrument <symbol>  Instrument for Pine execution
  --timeframe <tf>       Timeframe for OHLC fetch (default: 1m)
  --from <iso>           Inclusive start datetime
  --to <iso>             Inclusive end datetime
  --file <path>          Read Pine code from a local file
  --code "<pine>"        Pass Pine code inline
  --input Name=Value     Repeatable Pine input override
  --max-bars <n>         Limit bars before execution
  --max-logs <n>         Limit returned logs
  --json                 Print the raw JSON response
  --list-instruments     List available instruments from /api/ohlc
  --range <symbol>       Show available datetime range for an instrument`);
}

main().catch((err) => {
  console.error(`Error: ${err.message}`);
  process.exitCode = 1;
});
