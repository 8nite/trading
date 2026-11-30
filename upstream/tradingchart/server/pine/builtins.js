/**
 * Pine Script Built-in Functions
 * Provides all ta.*, math.*, strategy.*, input.*, plot, and drawing built-ins.
 */

export function registerBuiltins(env) {
  // ============================================================
  // Technical Analysis Functions (ta.*)
  // ============================================================

  env.setFunc('ta.sma', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || source === undefined || length === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0;
    for (let i = series.length - length; i < series.length; i++) {
      if (series[i] === null || series[i] === undefined) return null;
      sum += series[i];
    }
    return sum / length;
  });

  env.setFunc('ta.ema', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || source === undefined || length <= 0) return null;
    const key = `_ema_${args._callId || 'default'}_${length}`;
    const prev = ctx.getState(key);
    if (prev === null || prev === undefined) {
      // Use SMA for initial value
      const series = ctx.getSeries(args._sourceKey || '_arg0', source);
      if (series.length < length) return null;
      let sum = 0;
      for (let i = series.length - length; i < series.length; i++) {
        if (series[i] === null) return null;
        sum += series[i];
      }
      const sma = sum / length;
      ctx.setState(key, sma);
      return sma;
    }
    const k = 2 / (length + 1);
    const result = source * k + prev * (1 - k);
    ctx.setState(key, result);
    return result;
  });

  env.setFunc('ta.rma', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || source === undefined || length <= 0) return null;
    const key = `_rma_${args._callId || 'default'}_${length}`;
    const prev = ctx.getState(key);
    if (prev === null || prev === undefined) {
      const series = ctx.getSeries(args._sourceKey || '_arg0', source);
      if (series.length < length) return null;
      let sum = 0;
      for (let i = series.length - length; i < series.length; i++) {
        if (series[i] === null) return null;
        sum += series[i];
      }
      const sma = sum / length;
      ctx.setState(key, sma);
      return sma;
    }
    const result = (prev * (length - 1) + source) / length;
    ctx.setState(key, result);
    return result;
  });

  env.setFunc('ta.wma', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0, weightSum = 0;
    for (let i = 0; i < length; i++) {
      const idx = series.length - length + i;
      const w = i + 1;
      if (series[idx] === null) return null;
      sum += series[idx] * w;
      weightSum += w;
    }
    return sum / weightSum;
  });

  env.setFunc('ta.vwma', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const srcSeries = ctx.getSeries(args._sourceKey || '_arg0', source);
    const volSeries = ctx.getSeries('volume', ctx.bar.volume);
    if (srcSeries.length < length || volSeries.length < length) return null;
    let num = 0, den = 0;
    for (let i = srcSeries.length - length; i < srcSeries.length; i++) {
      if (srcSeries[i] === null || volSeries[i] === null) return null;
      num += srcSeries[i] * volSeries[i];
      den += volSeries[i];
    }
    return den === 0 ? null : num / den;
  });

  env.setFunc('ta.rsi', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;

    const key = `_rsi_${args._callId || 'default'}_${length}`;
    const prevState = ctx.getState(key);
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);

    if (series.length < 2) {
      ctx.setState(key, { avgGain: null, avgLoss: null });
      return null;
    }

    const change = series[series.length - 1] - series[series.length - 2];
    const gain = change > 0 ? change : 0;
    const loss = change < 0 ? -change : 0;

    if (!prevState || prevState.avgGain === null) {
      if (series.length < length + 1) {
        ctx.setState(key, { avgGain: null, avgLoss: null });
        return null;
      }
      let sumGain = 0, sumLoss = 0;
      for (let i = series.length - length; i < series.length; i++) {
        const c = series[i] - (series[i - 1] ?? series[i]);
        sumGain += c > 0 ? c : 0;
        sumLoss += c < 0 ? -c : 0;
      }
      const avgGain = sumGain / length;
      const avgLoss = sumLoss / length;
      ctx.setState(key, { avgGain, avgLoss });
      if (avgLoss === 0) return 100;
      const rs = avgGain / avgLoss;
      return 100 - 100 / (1 + rs);
    }

    const avgGain = (prevState.avgGain * (length - 1) + gain) / length;
    const avgLoss = (prevState.avgLoss * (length - 1) + loss) / length;
    ctx.setState(key, { avgGain, avgLoss });
    if (avgLoss === 0) return 100;
    const rs = avgGain / avgLoss;
    return 100 - 100 / (1 + rs);
  });

  env.setFunc('ta.macd', (args, ctx) => {
    const source = args[0];
    const fastLen = args[1] || 12;
    const slowLen = args[2] || 26;
    const sigLen = args[3] || 9;

    const fastArgs = [source, fastLen];
    fastArgs._sourceKey = args._sourceKey || '_arg0';
    const slowArgs = [source, slowLen];
    slowArgs._sourceKey = args._sourceKey || '_arg0';
    const fast = env.callFunc('ta.ema', fastArgs, ctx, `macd_fast_${args._callId || ''}`);
    const slow = env.callFunc('ta.ema', slowArgs, ctx, `macd_slow_${args._callId || ''}`);

    if (fast === null || slow === null) return [null, null, null];
    const macdLine = fast - slow;
    const sigArgs = [macdLine, sigLen];
    sigArgs._sourceKey = `macdline_${args._callId || ''}`;
    const signal = env.callFunc('ta.ema', sigArgs, ctx, `macd_sig_${args._callId || ''}`);
    const hist = signal !== null ? macdLine - signal : null;
    return [macdLine, signal, hist];
  });

  env.setFunc('ta.atr', (args, ctx) => {
    const length = Math.floor(args[0]);
    const h = ctx.bar.high;
    const l = ctx.bar.low;
    const prevClose = ctx.getSeriesValue('close', 1);
    if (prevClose === null) return ctx.bar.high - ctx.bar.low;

    const tr = Math.max(h - l, Math.abs(h - prevClose), Math.abs(l - prevClose));
    const rmaArgs = [tr, length];
    rmaArgs._sourceKey = `atr_tr_${args._callId || ''}`;
    return env.callFunc('ta.rma', rmaArgs, ctx, `atr_${args._callId || ''}`);
  });

  env.setFunc('ta.tr', (args, ctx) => {
    const h = ctx.bar.high;
    const l = ctx.bar.low;
    const prevClose = ctx.getSeriesValue('close', 1);
    if (prevClose === null) return h - l;
    return Math.max(h - l, Math.abs(h - prevClose), Math.abs(l - prevClose));
  });

  env.setFunc('ta.stoch', (args, ctx) => {
    const source = args[0];
    const high = args[1];
    const low = args[2];
    const length = Math.floor(args[3]);
    const hhArgs = [high, length];
    hhArgs._sourceKey = args._sourceKey2 || 'high';
    const llArgs = [low, length];
    llArgs._sourceKey = `stoch_low_${args._callId || ''}`;
    const hh = env.callFunc('ta.highest', hhArgs, ctx, `stoch_hh_${args._callId || ''}`);
    const ll = env.callFunc('ta.lowest', llArgs, ctx, `stoch_ll_${args._callId || ''}`);
    if (hh === null || ll === null || hh === ll) return null;
    return 100 * (source - ll) / (hh - ll);
  });

  env.setFunc('ta.bb', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    const mult = args[2] || 2;

    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return [null, null, null];

    let sum = 0;
    let sumSq = 0;
    for (let i = series.length - length; i < series.length; i++) {
      const v = series[i];
      sum += v;
      sumSq += v * v;
    }
    const basis = sum / length;
    const variance = Math.max(sumSq / length - basis * basis, 0);
    const stdev = Math.sqrt(variance);
    return [basis, basis + mult * stdev, basis - mult * stdev];
  });

  env.setFunc('ta.highest', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let max = -Infinity;
    for (let i = series.length - length; i < series.length; i++) {
      if (series[i] === null) return null;
      if (series[i] > max) max = series[i];
    }
    return max;
  });

  env.setFunc('ta.lowest', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let min = Infinity;
    for (let i = series.length - length; i < series.length; i++) {
      if (series[i] === null) return null;
      if (series[i] < min) min = series[i];
    }
    return min;
  });

  env.setFunc('ta.crossover', (args, ctx) => {
    const a = args[0], b = args[1];
    const prevA = ctx.getSeriesValue(args._sourceKey || '_arg0', 1);
    const prevB = ctx.getSeriesValue(args._sourceKey2 || '_arg1', 1);
    if (prevA === null || prevB === null || a === null || b === null) return false;
    return prevA <= prevB && a > b;
  });

  env.setFunc('ta.crossunder', (args, ctx) => {
    const a = args[0], b = args[1];
    const prevA = ctx.getSeriesValue(args._sourceKey || '_arg0', 1);
    const prevB = ctx.getSeriesValue(args._sourceKey2 || '_arg1', 1);
    if (prevA === null || prevB === null || a === null || b === null) return false;
    return prevA >= prevB && a < b;
  });

  env.setFunc('ta.cross', (args, ctx) => {
    return env.callFunc('ta.crossover', args, ctx) || env.callFunc('ta.crossunder', args, ctx);
  });

  env.setFunc('ta.change', (args, ctx) => {
    const source = args[0];
    const length = args[1] || 1;
    const prev = ctx.getSeriesValue(args._sourceKey || '_arg0', length);
    if (source === null || prev === null) return null;
    return source - prev;
  });

  env.setFunc('ta.mom', (args, ctx) => {
    return env.callFunc('ta.change', args, ctx);
  });

  env.setFunc('ta.roc', (args, ctx) => {
    const source = args[0];
    const length = args[1] || 1;
    const prev = ctx.getSeriesValue(args._sourceKey || '_arg0', length);
    if (source === null || prev === null || prev === 0) return null;
    return 100 * (source - prev) / prev;
  });

  env.setFunc('ta.cci', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0;
    for (let i = series.length - length; i < series.length; i++) {
      sum += series[i];
    }
    const sma = sum / length;
    let madSum = 0;
    for (let i = series.length - length; i < series.length; i++) {
      madSum += Math.abs(series[i] - sma);
    }
    const mad = madSum / length;
    return mad === 0 ? 0 : (source - sma) / (0.015 * mad);
  });

  env.setFunc('ta.mfi', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;

    const key = `_mfi_${args._callId || 'default'}_${length}`;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    const volSeries = ctx.getSeries('volume', ctx.bar.volume);

    if (series.length < length + 1) return null;

    let posFlow = 0, negFlow = 0;
    for (let i = series.length - length; i < series.length; i++) {
      const flow = series[i] * (volSeries[i] || 0);
      if (series[i] > (series[i - 1] || 0)) posFlow += flow;
      else negFlow += flow;
    }

    if (negFlow === 0) return 100;
    const ratio = posFlow / negFlow;
    return 100 - 100 / (1 + ratio);
  });

  env.setFunc('ta.obv', (args, ctx) => {
    const key = `_obv_${args._callId || 'default'}`;
    const prev = ctx.getState(key) || 0;
    const prevClose = ctx.getSeriesValue('close', 1);
    const vol = ctx.bar.volume || 0;
    let result;
    if (prevClose === null) result = vol;
    else if (ctx.bar.close > prevClose) result = prev + vol;
    else if (ctx.bar.close < prevClose) result = prev - vol;
    else result = prev;
    ctx.setState(key, result);
    return result;
  });

  env.setFunc('ta.pivothigh', (args, ctx) => {
    let source, leftBars, rightBars;
    if (args.length === 2) {
      source = ctx.bar.high;
      leftBars = Math.floor(args[0]);
      rightBars = Math.floor(args[1]);
    } else {
      source = args[0];
      leftBars = Math.floor(args[1]);
      rightBars = Math.floor(args[2]);
    }
    const series = ctx.getSeries(args._sourceKey || 'high', source);
    const pivotIdx = series.length - 1 - rightBars;
    if (pivotIdx < leftBars || pivotIdx < 0) return null;
    const pivotVal = series[pivotIdx];
    for (let i = pivotIdx - leftBars; i < pivotIdx; i++) {
      if (series[i] >= pivotVal) return null;
    }
    for (let i = pivotIdx + 1; i <= pivotIdx + rightBars; i++) {
      if (series[i] >= pivotVal) return null;
    }
    return pivotVal;
  });

  env.setFunc('ta.pivotlow', (args, ctx) => {
    let source, leftBars, rightBars;
    if (args.length === 2) {
      source = ctx.bar.low;
      leftBars = Math.floor(args[0]);
      rightBars = Math.floor(args[1]);
    } else {
      source = args[0];
      leftBars = Math.floor(args[1]);
      rightBars = Math.floor(args[2]);
    }
    const series = ctx.getSeries(args._sourceKey || 'low', source);
    const pivotIdx = series.length - 1 - rightBars;
    if (pivotIdx < leftBars || pivotIdx < 0) return null;
    const pivotVal = series[pivotIdx];
    for (let i = pivotIdx - leftBars; i < pivotIdx; i++) {
      if (series[i] <= pivotVal) return null;
    }
    for (let i = pivotIdx + 1; i <= pivotIdx + rightBars; i++) {
      if (series[i] <= pivotVal) return null;
    }
    return pivotVal;
  });

  env.setFunc('ta.stdev', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0;
    let sumSq = 0;
    for (let i = series.length - length; i < series.length; i++) {
      const v = series[i];
      sum += v;
      sumSq += v * v;
    }
    const sma = sum / length;
    const variance = sumSq / length - sma * sma;
    return Math.sqrt(Math.max(variance, 0));
  });

  env.setFunc('ta.variance', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0;
    let sumSq = 0;
    for (let i = series.length - length; i < series.length; i++) {
      const v = series[i];
      sum += v;
      sumSq += v * v;
    }
    const sma = sum / length;
    return Math.max(sumSq / length - sma * sma, 0);
  });

  env.setFunc('ta.correlation', (args, ctx) => {
    const src1 = args[0], src2 = args[1], length = Math.floor(args[2]);
    if (src1 === null || src2 === null || length <= 0) return null;
    const s1 = ctx.getSeries(args._sourceKey || '_arg0', src1);
    const s2 = ctx.getSeries(args._sourceKey2 || '_arg1', src2);
    if (s1.length < length || s2.length < length) return null;

    let sumX = 0, sumY = 0, sumXY = 0, sumX2 = 0, sumY2 = 0;
    for (let i = s1.length - length; i < s1.length; i++) {
      sumX += s1[i]; sumY += s2[i];
      sumXY += s1[i] * s2[i];
      sumX2 += s1[i] * s1[i]; sumY2 += s2[i] * s2[i];
    }
    const denom = Math.sqrt((length * sumX2 - sumX * sumX) * (length * sumY2 - sumY * sumY));
    return denom === 0 ? 0 : (length * sumXY - sumX * sumY) / denom;
  });

  // Shortcut aliases (without ta. prefix)
  const taFuncs = ['sma', 'ema', 'rma', 'wma', 'vwma', 'rsi', 'macd', 'atr', 'tr', 'stoch', 'bb',
                   'highest', 'lowest', 'crossover', 'crossunder', 'cross', 'change', 'mom', 'roc',
                   'cci', 'mfi', 'obv', 'pivothigh', 'pivotlow', 'stdev', 'variance', 'correlation'];
  for (const fn of taFuncs) {
    env.setFunc(fn, (...a) => env.callFunc(`ta.${fn}`, ...a));
  }

  // ============================================================
  // Math Functions
  // ============================================================

  env.setFunc('math.abs', (args) => args[0] === null ? null : Math.abs(args[0]));
  env.setFunc('math.ceil', (args) => args[0] === null ? null : Math.ceil(args[0]));
  env.setFunc('math.floor', (args) => args[0] === null ? null : Math.floor(args[0]));
  env.setFunc('math.round', (args) => {
    if (args[0] === null) return null;
    const precision = args[1] || 0;
    const factor = Math.pow(10, precision);
    return Math.round(args[0] * factor) / factor;
  });
  env.setFunc('math.max', (args) => {
    const vals = args.filter(v => v !== null && v !== undefined);
    return vals.length === 0 ? null : Math.max(...vals);
  });
  env.setFunc('math.min', (args) => {
    const vals = args.filter(v => v !== null && v !== undefined);
    return vals.length === 0 ? null : Math.min(...vals);
  });
  env.setFunc('math.pow', (args) => args[0] === null ? null : Math.pow(args[0], args[1]));
  env.setFunc('math.sqrt', (args) => args[0] === null ? null : Math.sqrt(args[0]));
  env.setFunc('math.log', (args) => args[0] === null ? null : Math.log(args[0]));
  env.setFunc('math.log10', (args) => args[0] === null ? null : Math.log10(args[0]));
  env.setFunc('math.exp', (args) => args[0] === null ? null : Math.exp(args[0]));
  env.setFunc('math.sign', (args) => args[0] === null ? null : Math.sign(args[0]));
  env.setFunc('math.avg', (args) => {
    const vals = args.filter(v => v !== null && v !== undefined);
    return vals.length === 0 ? null : vals.reduce((a, b) => a + b, 0) / vals.length;
  });
  env.setFunc('math.sum', (args, ctx) => {
    const source = args[0];
    const length = Math.floor(args[1]);
    if (source === null || length <= 0) return null;
    const series = ctx.getSeries(args._sourceKey || '_arg0', source);
    if (series.length < length) return null;
    let sum = 0;
    for (let i = series.length - length; i < series.length; i++) {
      if (series[i] === null) return null;
      sum += series[i];
    }
    return sum;
  });
  env.setFunc('math.todegrees', (args) => args[0] === null ? null : args[0] * 180 / Math.PI);
  env.setFunc('math.toradians', (args) => args[0] === null ? null : args[0] * Math.PI / 180);
  env.setFunc('math.sin', (args) => args[0] === null ? null : Math.sin(args[0]));
  env.setFunc('math.cos', (args) => args[0] === null ? null : Math.cos(args[0]));
  env.setFunc('math.tan', (args) => args[0] === null ? null : Math.tan(args[0]));
  env.setFunc('math.asin', (args) => args[0] === null ? null : Math.asin(args[0]));
  env.setFunc('math.acos', (args) => args[0] === null ? null : Math.acos(args[0]));
  env.setFunc('math.atan', (args) => args[0] === null ? null : Math.atan(args[0]));
  env.setFunc('math.random', () => Math.random());

  // ============================================================
  // Utility Functions
  // ============================================================

  env.setFunc('na', (args) => args[0] === null || args[0] === undefined || (typeof args[0] === 'number' && isNaN(args[0])));
  env.setFunc('nz', (args) => {
    const val = args[0];
    const replacement = args[1] !== undefined ? args[1] : 0;
    return (val === null || val === undefined || (typeof val === 'number' && isNaN(val))) ? replacement : val;
  });
  env.setFunc('fixnan', (args, ctx) => {
    const val = args[0];
    if (val !== null && val !== undefined && !isNaN(val)) return val;
    const key = `_fixnan_${args._callId || 'default'}`;
    return ctx.getState(key) || 0;
  });

  // ============================================================
  // String Functions
  // ============================================================

  env.setFunc('str.tostring', (args) => String(args[0] ?? 'NaN'));
  env.setFunc('str.tonumber', (args) => args[0] !== null ? parseFloat(args[0]) : null);
  env.setFunc('str.contains', (args) => typeof args[0] === 'string' && typeof args[1] === 'string' ? args[0].includes(args[1]) : false);
  env.setFunc('str.startswith', (args) => typeof args[0] === 'string' ? args[0].startsWith(args[1] || '') : false);
  env.setFunc('str.endswith', (args) => typeof args[0] === 'string' ? args[0].endsWith(args[1] || '') : false);
  env.setFunc('str.length', (args) => typeof args[0] === 'string' ? args[0].length : 0);
  env.setFunc('str.replace', (args) => typeof args[0] === 'string' ? args[0].replace(args[1], args[2]) : '');
  env.setFunc('str.replace_all', (args) => typeof args[0] === 'string' ? args[0].replaceAll(args[1], args[2]) : '');
  env.setFunc('str.upper', (args) => typeof args[0] === 'string' ? args[0].toUpperCase() : '');
  env.setFunc('str.lower', (args) => typeof args[0] === 'string' ? args[0].toLowerCase() : '');
  env.setFunc('str.trim', (args) => typeof args[0] === 'string' ? args[0].trim() : '');
  env.setFunc('str.split', (args) => typeof args[0] === 'string' ? args[0].split(args[1] || ',') : []);
  env.setFunc('str.substring', (args) => typeof args[0] === 'string' ? args[0].substring(args[1] || 0, args[2]) : '');
  env.setFunc('str.format', (args) => {
    let s = args[0] || '';
    for (let i = 1; i < args.length; i++) {
      s = s.replace(`{${i - 1}}`, String(args[i] ?? ''));
    }
    return s;
  });

  // ============================================================
  // Array Functions
  // ============================================================

  env.setFunc('array.new_float', (args) => {
    const size = args[0] || 0;
    const val = args[1] !== undefined ? args[1] : null;
    return new Array(size).fill(val);
  });
  env.setFunc('array.new_int', (args) => {
    const size = args[0] || 0;
    const val = args[1] !== undefined ? args[1] : 0;
    return new Array(size).fill(val);
  });
  env.setFunc('array.new_bool', (args) => new Array(args[0] || 0).fill(args[1] || false));
  env.setFunc('array.new_string', (args) => new Array(args[0] || 0).fill(args[1] || ''));
  env.setFunc('array.new', (args) => new Array(args[0] || 0).fill(args[1] ?? null));
  env.setFunc('array.size', (args) => Array.isArray(args[0]) ? args[0].length : 0);
  env.setFunc('array.get', (args) => Array.isArray(args[0]) ? args[0][args[1]] ?? null : null);
  env.setFunc('array.set', (args) => { if (Array.isArray(args[0])) args[0][args[1]] = args[2]; return args[2]; });
  env.setFunc('array.push', (args) => { if (Array.isArray(args[0])) args[0].push(args[1]); return null; });
  env.setFunc('array.pop', (args) => Array.isArray(args[0]) ? args[0].pop() : null);
  env.setFunc('array.shift', (args) => Array.isArray(args[0]) ? args[0].shift() : null);
  env.setFunc('array.unshift', (args) => { if (Array.isArray(args[0])) args[0].unshift(args[1]); return null; });
  env.setFunc('array.remove', (args) => { if (Array.isArray(args[0])) { const i = args[0].indexOf(args[1]); if (i > -1) args[0].splice(i, 1); } return null; });
  env.setFunc('array.includes', (args) => Array.isArray(args[0]) ? args[0].includes(args[1]) : false);
  env.setFunc('array.indexof', (args) => Array.isArray(args[0]) ? args[0].indexOf(args[1]) : -1);
  env.setFunc('array.slice', (args) => Array.isArray(args[0]) ? args[0].slice(args[1], args[2]) : []);
  env.setFunc('array.sort', (args) => { if (Array.isArray(args[0])) args[0].sort((a, b) => a - b); return args[0]; });
  env.setFunc('array.reverse', (args) => { if (Array.isArray(args[0])) args[0].reverse(); return args[0]; });
  env.setFunc('array.clear', (args) => { if (Array.isArray(args[0])) args[0].length = 0; return null; });
  env.setFunc('array.copy', (args) => Array.isArray(args[0]) ? [...args[0]] : []);
  env.setFunc('array.concat', (args) => {
    if (!Array.isArray(args[0])) return [];
    return args[0].concat(args[1] || []);
  });
  env.setFunc('array.join', (args) => Array.isArray(args[0]) ? args[0].join(args[1] || ',') : '');
  env.setFunc('array.max', (args) => Array.isArray(args[0]) && args[0].length > 0 ? Math.max(...args[0].filter(v => v !== null)) : null);
  env.setFunc('array.min', (args) => Array.isArray(args[0]) && args[0].length > 0 ? Math.min(...args[0].filter(v => v !== null)) : null);
  env.setFunc('array.avg', (args) => {
    if (!Array.isArray(args[0]) || args[0].length === 0) return null;
    const vals = args[0].filter(v => v !== null);
    return vals.reduce((a, b) => a + b, 0) / vals.length;
  });
  env.setFunc('array.sum', (args) => {
    if (!Array.isArray(args[0])) return 0;
    return args[0].filter(v => v !== null).reduce((a, b) => a + b, 0);
  });
  env.setFunc('array.from', (args) => [...args]);
  // Drawing-object arrays — just use plain JS arrays (no actual rendering in backtest)
  env.setFunc('array.new_box',   (args) => new Array(args[0] || 0).fill(null));
  env.setFunc('array.new_label', (args) => new Array(args[0] || 0).fill(null));
  env.setFunc('array.new_line',  (args) => new Array(args[0] || 0).fill(null));
  env.setFunc('array.fill',      (args) => { if (Array.isArray(args[0])) args[0].fill(args[1] ?? null); return null; });

  // ============================================================
  // Color Functions
  // ============================================================

  // color(na) — type constructor that creates a transparent/na color
  env.setFunc('color', (args) => {
    const val = args[0];
    if (val === null || val === undefined) return null;
    return val;
  });

  env.setFunc('color.new', (args) => {
    const c = args[0] || '#000000';
    const transp = args[1] || 0;
    const alpha = Math.round(255 * (1 - transp / 100));
    return { color: c, alpha, transp };
  });
  env.setFunc('color.rgb', (args) => {
    const r = args[0] || 0, g = args[1] || 0, b = args[2] || 0;
    const transp = args[3] || 0;
    const hex = `#${r.toString(16).padStart(2, '0')}${g.toString(16).padStart(2, '0')}${b.toString(16).padStart(2, '0')}`;
    return { color: hex, transp };
  });

  // ============================================================
  // Input Functions
  // User-supplied overrides (passed via API options.inputs) are keyed by
  // the input's title string and take priority over the script default.
  // ============================================================

  function resolveInput(args, ctx, coerce) {
    const title = ctx.namedArgs?.title ?? args[1];
    if (title && ctx.inputValues && title in ctx.inputValues) {
      return coerce(ctx.inputValues[title]);
    }
    const val = ctx.namedArgs?.defval ?? args[0];
    return coerce(val);
  }

  env.setFunc('input', (args, ctx) => args[0]);
  env.setFunc('input.int', (args, ctx) =>
    resolveInput(args, ctx, v => typeof v === 'number' ? Math.floor(v) : (parseInt(v) || 0))
  );
  env.setFunc('input.float', (args, ctx) =>
    resolveInput(args, ctx, v => typeof v === 'number' ? v : (parseFloat(v) || 0))
  );
  env.setFunc('input.bool', (args, ctx) =>
    resolveInput(args, ctx, v => Boolean(v))
  );
  env.setFunc('input.string', (args, ctx) =>
    resolveInput(args, ctx, v => String(v ?? ''))
  );
  env.setFunc('input.source', (args, ctx) =>
    resolveInput(args, ctx, v => v ?? 'close')
  );
  env.setFunc('input.timeframe', (args, ctx) =>
    resolveInput(args, ctx, v => v ?? '')
  );
  env.setFunc('input.color', (args, ctx) =>
    resolveInput(args, ctx, v => v ?? '#000000')
  );
  env.setFunc('input.session', (args, ctx) =>
    resolveInput(args, ctx, v => String(v ?? ''))
  );

  // ============================================================
  // Plot / Drawing Functions (collect into output)
  // ============================================================

  env.setFunc('plot', (args, ctx) => {
    const value = args[0];
    const title = ctx.namedArgs?.title || `plot_${ctx.plotCount++}`;
    const color = ctx.namedArgs?.color || '#2196F3';
    const linewidth = ctx.namedArgs?.linewidth || 1;
    const style = ctx.namedArgs?.style || 'line';
    ctx.addPlot(title, value, { color, linewidth, style });
    return value;
  });

  env.setFunc('plotshape', (args, ctx) => {
    const condition = args[0];
    if (!condition) return null;
    const title = ctx.namedArgs?.title || `shape_${ctx.plotCount++}`;
    const location = ctx.namedArgs?.location || 'belowbar';
    const color = ctx.namedArgs?.color || '#00BCD4';
    const style = ctx.namedArgs?.style || 'shape_triangleup';
    const text = ctx.namedArgs?.text || '';
    const size = ctx.namedArgs?.size || 'size_small';
    ctx.addMarker(title, { location, color, style, text, size });
    return null;
  });

  env.setFunc('plotchar', (args, ctx) => {
    const condition = args[0];
    if (!condition) return null;
    const char = ctx.namedArgs?.char || '•';
    const title = ctx.namedArgs?.title || `char_${ctx.plotCount++}`;
    const location = ctx.namedArgs?.location || 'belowbar';
    const color = ctx.namedArgs?.color || '#FF5722';
    ctx.addMarker(title, { location, color, style: 'char', text: char });
    return null;
  });

  env.setFunc('plotarrow', (args, ctx) => {
    const value = args[0];
    if (value === null || value === 0) return null;
    const title = ctx.namedArgs?.title || `arrow_${ctx.plotCount++}`;
    const colorup = ctx.namedArgs?.colorup || '#4CAF50';
    const colordown = ctx.namedArgs?.colordown || '#F44336';
    ctx.addMarker(title, {
      location: value > 0 ? 'belowbar' : 'abovebar',
      color: value > 0 ? colorup : colordown,
      style: value > 0 ? 'shape_triangleup' : 'shape_triangledown',
      text: ''
    });
    return null;
  });

  env.setFunc('hline', (args, ctx) => {
    const price = args[0];
    const title = ctx.namedArgs?.title || `hline_${ctx.plotCount++}`;
    const color = ctx.namedArgs?.color || '#787B86';
    const linestyle = ctx.namedArgs?.linestyle || 'dashed';
    ctx.addDrawing({ type: 'hline', price, title, color, linestyle });
    return { id: title, price };
  });

  env.setFunc('fill', (args, ctx) => {
    const p1 = args[0], p2 = args[1];
    const color = ctx.namedArgs?.color || 'rgba(33,150,243,0.1)';
    ctx.addDrawing({ type: 'fill', p1, p2, color });
    return null;
  });

  env.setFunc('bgcolor', (args, ctx) => {
    const color = args[0];
    if (!color) return null;
    ctx.addDrawing({ type: 'bgcolor', color, barIndex: ctx.barIndex });
    return null;
  });

  env.setFunc('barcolor', (args, ctx) => {
    const color = args[0];
    if (!color) return null;
    ctx.addDrawing({ type: 'barcolor', color, barIndex: ctx.barIndex });
    return null;
  });

  // Line drawing functions
  env.setFunc('line.new', (args, ctx) => {
    const x1 = args[0], y1 = args[1], x2 = args[2], y2 = args[3];
    const color = ctx.namedArgs?.color || '#2196F3';
    const width = ctx.namedArgs?.width || 1;
    const style = ctx.namedArgs?.style || 'solid';
    const extend = ctx.namedArgs?.extend || 'none';
    const id = `line_${ctx.drawingCount++}`;
    ctx.addDrawing({ type: 'line', id, x1, y1, x2, y2, color, width, style, extend });
    return id;
  });

  env.setFunc('line.set_x1', (args, ctx) => { ctx.updateDrawing(args[0], { x1: args[1] }); });
  env.setFunc('line.set_y1', (args, ctx) => { ctx.updateDrawing(args[0], { y1: args[1] }); });
  env.setFunc('line.set_x2', (args, ctx) => { ctx.updateDrawing(args[0], { x2: args[1] }); });
  env.setFunc('line.set_y2', (args, ctx) => { ctx.updateDrawing(args[0], { y2: args[1] }); });
  env.setFunc('line.set_xy1', (args, ctx) => { ctx.updateDrawing(args[0], { x1: args[1], y1: args[2] }); });
  env.setFunc('line.set_xy2', (args, ctx) => { ctx.updateDrawing(args[0], { x2: args[1], y2: args[2] }); });
  env.setFunc('line.set_color', (args, ctx) => { ctx.updateDrawing(args[0], { color: args[1] }); });
  env.setFunc('line.delete', (args, ctx) => { ctx.removeDrawing(args[0]); });

  // Label drawing functions
  env.setFunc('label.new', (args, ctx) => {
    const x = ctx.namedArgs?.x ?? args[0];
    const y = ctx.namedArgs?.y ?? args[1];
    const text = ctx.namedArgs?.text || args[2] || '';
    const color = ctx.namedArgs?.color || args[3] || '#2196F3';
    const textcolor = ctx.namedArgs?.textcolor || args[4] || '#FFFFFF';
    const style = ctx.namedArgs?.style || args[5] || 'label_down';
    const size = ctx.namedArgs?.size || args[6] || 'size_normal';
    const id = `label_${ctx.drawingCount++}`;
    ctx.addDrawing({ type: 'label', id, x, y, text, color, textcolor, style, size });
    return id;
  });

  env.setFunc('label.set_text', (args, ctx) => { ctx.updateDrawing(args[0], { text: args[1] }); });
  env.setFunc('label.set_x', (args, ctx) => { ctx.updateDrawing(args[0], { x: args[1] }); });
  env.setFunc('label.set_y', (args, ctx) => { ctx.updateDrawing(args[0], { y: args[1] }); });
  env.setFunc('label.set_xy', (args, ctx) => { ctx.updateDrawing(args[0], { x: args[1], y: args[2] }); });
  env.setFunc('label.set_color', (args, ctx) => { ctx.updateDrawing(args[0], { color: args[1] }); });
  env.setFunc('label.set_textcolor', (args, ctx) => { ctx.updateDrawing(args[0], { textcolor: args[1] }); });
  env.setFunc('label.delete', (args, ctx) => { ctx.removeDrawing(args[0]); });

  // Box drawing
  env.setFunc('box.new', (args, ctx) => {
    const left = ctx.namedArgs?.left ?? args[0];
    const top = ctx.namedArgs?.top ?? args[1];
    const right = ctx.namedArgs?.right ?? args[2];
    const bottom = ctx.namedArgs?.bottom ?? args[3];
    const borderColor = ctx.namedArgs?.border_color || args[4] || '#2196F3';
    const bgColor = ctx.namedArgs?.bgcolor || args[5] || 'rgba(33,150,243,0.1)';
    const borderWidth = ctx.namedArgs?.border_width || args[6] || 1;
    const extend = ctx.namedArgs?.extend || args[7] || 'none';
    const id = `box_${ctx.drawingCount++}`;
    ctx.addDrawing({ type: 'box', id, left, top, right, bottom, borderColor, bgColor, borderWidth, extend });
    return id;
  });
  env.setFunc('box.delete', (args, ctx) => { ctx.removeDrawing(args[0]); });

  // ============================================================
  // Log Functions
  // ============================================================

  env.setFunc('log.info', (args, ctx) => { ctx.addLog('info', args[0], args.slice(1)); });
  env.setFunc('log.warning', (args, ctx) => { ctx.addLog('warning', args[0], args.slice(1)); });
  env.setFunc('log.error', (args, ctx) => { ctx.addLog('error', args[0], args.slice(1)); });

  // ============================================================
  // Built-in Variables
  // ============================================================

  env.setConst('syminfo.ticker', 'UNKNOWN');
  env.setConst('syminfo.tickerid', 'UNKNOWN');
  env.setConst('syminfo.currency', 'USD');
  env.setConst('syminfo.pointvalue', 1);
  env.setConst('syminfo.mintick', 0.01);
  env.setConst('timeframe.period', '1');
  env.setConst('timeframe.multiplier', 1);
  env.setConst('timeframe.isintraday', true);
  env.setConst('timeframe.isdaily', false);
  env.setConst('timeframe.isweekly', false);
  env.setConst('timeframe.ismonthly', false);

  // Color constants
  const colors = {
    'color.aqua': '#00BCD4', 'color.black': '#000000', 'color.blue': '#2196F3',
    'color.fuchsia': '#E040FB', 'color.gray': '#787B86', 'color.green': '#4CAF50',
    'color.lime': '#00E676', 'color.maroon': '#880E4F', 'color.navy': '#0D47A1',
    'color.olive': '#827717', 'color.orange': '#FF9800', 'color.purple': '#9C27B0',
    'color.red': '#F44336', 'color.silver': '#B0BEC5', 'color.teal': '#009688',
    'color.white': '#FFFFFF', 'color.yellow': '#FFEB3B'
  };
  for (const [k, v] of Object.entries(colors)) {
    env.setConst(k, v);
  }

  // Plot styles
  env.setConst('plot.style_line', 'line');
  env.setConst('plot.style_histogram', 'histogram');
  env.setConst('plot.style_cross', 'cross');
  env.setConst('plot.style_area', 'area');
  env.setConst('plot.style_columns', 'columns');
  env.setConst('plot.style_circles', 'circles');
  env.setConst('plot.style_stepline', 'stepline');

  // Shape styles
  env.setConst('shape.triangleup', 'shape_triangleup');
  env.setConst('shape.triangledown', 'shape_triangledown');
  env.setConst('shape.cross', 'shape_cross');
  env.setConst('shape.circle', 'shape_circle');
  env.setConst('shape.flag', 'shape_flag');
  env.setConst('shape.diamond', 'shape_diamond');
  env.setConst('shape.arrowup', 'shape_arrowup');
  env.setConst('shape.arrowdown', 'shape_arrowdown');
  env.setConst('shape.square', 'shape_square');
  env.setConst('shape.labelup', 'shape_labelup');
  env.setConst('shape.labeldown', 'shape_labeldown');

  // Location constants
  env.setConst('location.abovebar', 'abovebar');
  env.setConst('location.belowbar', 'belowbar');
  env.setConst('location.top', 'top');
  env.setConst('location.bottom', 'bottom');
  env.setConst('location.absolute', 'absolute');

  // Size constants
  env.setConst('size.tiny', 'size_tiny');
  env.setConst('size.small', 'size_small');
  env.setConst('size.normal', 'size_normal');
  env.setConst('size.large', 'size_large');
  env.setConst('size.huge', 'size_huge');
  env.setConst('size.auto', 'size_auto');

  // Order direction
  env.setConst('strategy.long', 'long');
  env.setConst('strategy.short', 'short');
  env.setConst('strategy.cash', 'cash');
  env.setConst('strategy.percent_of_equity', 'percent_of_equity');
  env.setConst('strategy.fixed', 'fixed');
  env.setConst('strategy.commission.cash_per_contract', 'cash_per_contract');
  env.setConst('strategy.commission.cash_per_order', 'cash_per_order');
  env.setConst('strategy.commission.percent', 'percent');
  env.setConst('strategy.commission.cash_per_bar', 'cash_per_bar');
  env.setConst('order.ascending', 1);
  env.setConst('order.descending', -1);

  // Line styles
  env.setConst('line.style_solid', 'solid');
  env.setConst('line.style_dashed', 'dashed');
  env.setConst('line.style_dotted', 'dotted');

  // Extend
  env.setConst('extend.none', 'none');
  env.setConst('extend.left', 'left');
  env.setConst('extend.right', 'right');
  env.setConst('extend.both', 'both');

  // Label styles
  env.setConst('label.style_label_down', 'label_down');
  env.setConst('label.style_label_up', 'label_up');
  env.setConst('label.style_none', 'none');
  env.setConst('label.style_label_center', 'label_center');

  // ============================================================
  // Time / Session Functions
  // ============================================================

  // time(timeframe, session?, timezone?) → timestamp ms if bar is in session, else na (null)
  // session format: "HHMM-HHMM" or "HHMM-HHMM:1234567" (Pine weekday: 1=Sun…7=Sat)
  env.setFunc('time', (args, ctx) => {
    const session  = args[1];
    const timezone = args[2] || 'UTC';

    const barTs = ctx.bar?.timestamp;
    if (!barTs) return null;
    const date = barTs instanceof Date ? barTs : new Date(barTs);

    // If no session specified (or empty string = all hours), just return the bar timestamp
    if (!session || typeof session !== 'string' || session.trim() === '') {
      return date.getTime();
    }

    // Parse "HHMM-HHMM" or "HHMM-HHMM:1234567"
    const [timePart, daysPart] = session.split(':');
    const [startStr, endStr] = timePart.split('-');
    if (!startStr || !endStr) return date.getTime();

    const startMins = parseInt(startStr.slice(0, 2)) * 60 + parseInt(startStr.slice(2));
    const endMins   = parseInt(endStr.slice(0, 2))   * 60 + parseInt(endStr.slice(2));

    // Get local hour/minute/weekday in target timezone
    let h, m, jsWeekday;
    try {
      const fmt = new Intl.DateTimeFormat('en-US', {
        timeZone: timezone, hour: '2-digit', minute: '2-digit',
        weekday: 'short', hour12: false
      });
      const parts = Object.fromEntries(fmt.formatToParts(date).map(p => [p.type, p.value]));
      h = parseInt(parts.hour);   // Intl hour12:false can return 24 for midnight
      if (h === 24) h = 0;
      m = parseInt(parts.minute);
      // Convert short weekday to Pine weekday (1=Sun,2=Mon,…,7=Sat)
      const wdMap = { Sun: 1, Mon: 2, Tue: 3, Wed: 4, Thu: 5, Fri: 6, Sat: 7 };
      jsWeekday = wdMap[parts.weekday] ?? 1;
    } catch {
      return null;
    }

    // Day-of-week filter
    if (daysPart && !daysPart.includes(String(jsWeekday))) return null;

    // Session time check (supports overnight sessions like 2200-0400)
    const barMins = h * 60 + m;
    const inSession = startMins <= endMins
      ? barMins >= startMins && barMins < endMins
      : barMins >= startMins || barMins < endMins;

    return inSession ? date.getTime() : null;
  });

  // timestamp(year, month, day, hour, minute, second?) → unix ms
  env.setFunc('timestamp', (args, ctx) => {
    const [y, mo, d, h = 0, min = 0, s = 0] = args;
    return new Date(Date.UTC(y, mo - 1, d, h, min, s)).getTime();
  });

  // dayofweek(time?, tz?) — 1=Sun … 7=Sat
  env.setFunc('dayofweek', (args, ctx) => {
    const ts  = args[0] ?? (ctx.bar?.timestamp instanceof Date
      ? ctx.bar.timestamp.getTime() : Date.now());
    const tz  = args[1] || 'UTC';
    const d   = new Date(ts);
    try {
      const fmt   = new Intl.DateTimeFormat('en-US', { timeZone: tz, weekday: 'short' });
      const wdMap = { Sun: 1, Mon: 2, Tue: 3, Wed: 4, Thu: 5, Fri: 6, Sat: 7 };
      return wdMap[fmt.format(d).slice(0, 3)] ?? 1;
    } catch { return d.getUTCDay() + 1; }
  });

  env.setFunc('hour',   (args, ctx) => {
    const ts = args[0] ?? ctx.bar?.timestamp?.getTime?.() ?? Date.now();
    const tz = args[1] || 'UTC';
    try {
      const fmt = new Intl.DateTimeFormat('en-US', { timeZone: tz, hour: '2-digit', hour12: false });
      const h = parseInt(fmt.format(new Date(ts)));
      return h === 24 ? 0 : h;
    } catch { return new Date(ts).getUTCHours(); }
  });

  env.setFunc('minute', (args, ctx) => {
    const ts = args[0] ?? ctx.bar?.timestamp?.getTime?.() ?? Date.now();
    const tz = args[1] || 'UTC';
    try {
      const fmt = new Intl.DateTimeFormat('en-US', { timeZone: tz, minute: '2-digit' });
      return parseInt(fmt.format(new Date(ts)));
    } catch { return new Date(ts).getUTCMinutes(); }
  });

  env.setFunc('dayofmonth', (args, ctx) => {
    const ts  = args[0] ?? ctx.bar?.timestamp?.getTime?.() ?? Date.now();
    const tz  = args[1] || 'UTC';
    try {
      const fmt = new Intl.DateTimeFormat('en-US', { timeZone: tz, day: '2-digit' });
      return parseInt(fmt.format(new Date(ts)));
    } catch { return new Date(ts).getUTCDate(); }
  });

  env.setFunc('year', (args, ctx) => {
    const ts  = args[0] ?? ctx.bar?.timestamp?.getTime?.() ?? Date.now();
    const tz  = args[1] || 'UTC';
    try {
      const fmt = new Intl.DateTimeFormat('en-US', { timeZone: tz, year: 'numeric' });
      return parseInt(fmt.format(new Date(ts)));
    } catch { return new Date(ts).getUTCFullYear(); }
  });

  env.setFunc('month', (args, ctx) => {
    const ts  = args[0] ?? ctx.bar?.timestamp?.getTime?.() ?? Date.now();
    const tz  = args[1] || 'UTC';
    try {
      const fmt = new Intl.DateTimeFormat('en-US', { timeZone: tz, month: '2-digit' });
      return parseInt(fmt.format(new Date(ts)));
    } catch { return new Date(ts).getUTCMonth() + 1; }
  });

  // ============================================================
  // Type Cast Functions  (int(), float(), bool(), str.tostring(), etc.)
  // ============================================================
  env.setFunc('int',   (args) => args[0] == null ? null : Math.trunc(Number(args[0])));
  env.setFunc('float', (args) => args[0] == null ? null : Number(args[0]));
  env.setFunc('bool',  (args) => args[0] == null ? null : Boolean(args[0]));
  env.setFunc('color', (args) => args[0] ?? null);  // passthrough for color cast

  // Alert
  env.setFunc('alert', (args, ctx) => { ctx.addLog('alert', args[0]); });
  env.setFunc('alertcondition', (args, ctx) => { /* no-op for now */ });

  // Misc
  env.setFunc('request.security', (args, ctx) => args[0] ?? null);
  env.setFunc('ticker.new', (args) => args[0] ?? '');

  return env;
}
