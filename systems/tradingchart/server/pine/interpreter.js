/**
 * Pine Script Interpreter
 * Bar-by-bar execution engine. Processes AST against OHLC data sequentially.
 */

// Module-level Set for O(1) built-in series lookup (replaces per-call array literal)
const BUILTIN_SERIES = new Set(['close', 'open', 'high', 'low', 'volume', 'hl2', 'hlc3', 'ohlc4', 'hlcc4', 'src']);

import { Lexer } from './lexer.js';
import { Parser, NodeType } from './parser.js';
import { registerBuiltins } from './builtins.js';
import { StrategyEngine } from './strategy.js';

function normalizeLogLimit(value) {
  if (value === undefined || value === null) return Infinity;
  const num = Number(value);
  if (!Number.isFinite(num) || num < 0) return Infinity;
  return Math.floor(num);
}

class PineError extends Error {
  constructor(message, line) {
    super(`Pine error at line ${line}: ${message}`);
    this.pineError = true;
    this.line = line;
  }
}

class Environment {
  constructor() {
    this.variables = {};
    this.functions = {};
    this.constants = {};
    this.userFunctions = {};
  }

  setVar(name, value) { this.variables[name] = value; }
  getVar(name) {
    if (name in this.constants) return this.constants[name];
    return this.variables[name];
  }
  hasVar(name) { return name in this.variables || name in this.constants; }

  setFunc(name, fn) { this.functions[name] = fn; }
  getFunc(name) { return this.functions[name] || this.userFunctions[name]; }
  hasFunc(name) { return name in this.functions || name in this.userFunctions; }

  setConst(name, value) { this.constants[name] = value; }

  callFunc(name, args, ctx, callId) {
    const fn = this.getFunc(name);
    if (!fn) return null;
    args._callId = callId || name;
    return fn(args, ctx);
  }
}

class ExecutionContext {
  constructor(bars, env, strategy, options = {}) {
    this.bars = bars;
    this.env = env;
    this.strategy = strategy;
    this.barIndex = 0;
    this.bar = null;
    this.seriesData = {};        // name -> array of values
    this.stateData = {};         // persistent state for built-in functions
    this.plots = {};             // name -> { values: [], options: {} }
    this.markers = [];           // per-bar markers
    this.drawings = [];          // persistent drawings
    this.drawingMap = {};        // id -> drawing
    this.logs = [];
    this.plotCount = 0;
    this.drawingCount = 0;
    this.allPlots = {};          // finalised: name -> { values: [], options: {} }
    this.allMarkers = [];        // all markers across all bars
    this.allDrawings = [];
    this.namedArgs = {};
    this.inputValues = {};       // user-supplied input overrides
    this._flow = null;           // control flow: null | 'break' | 'continue' | { return: value }
    this.logLimit = normalizeLogLimit(options.maxLogs);
    this.droppedLogCount = 0;
    this.deferredErrorLog = null;
  }

  setBar(bar, index) {
    this.bar = bar;
    this.barIndex = index;
    this.markers = [];

    // Update built-in series
    this.pushSeries('open', bar.open);
    this.pushSeries('high', bar.high);
    this.pushSeries('low', bar.low);
    this.pushSeries('close', bar.close);
    this.pushSeries('volume', bar.volume || 0);
    this.pushSeries('hl2', (bar.high + bar.low) / 2);
    this.pushSeries('hlc3', (bar.high + bar.low + bar.close) / 3);
    this.pushSeries('ohlc4', (bar.open + bar.high + bar.low + bar.close) / 4);
    this.pushSeries('hlcc4', (bar.high + bar.low + bar.close + bar.close) / 4);
  }

  pushSeries(name, value) {
    if (!this.seriesData[name]) this.seriesData[name] = [];
    this.seriesData[name].push(value);
  }

  getSeries(name, currentValue) {
    if (!this.seriesData[name]) {
      this.seriesData[name] = [];
    }
    const series = this.seriesData[name];
    // If the last value is from a previous bar, push current
    if (series.length <= this.barIndex) {
      series.push(currentValue);
    }
    return series;
  }

  getSeriesValue(name, barsBack) {
    const series = this.seriesData[name];
    if (!series) return null;
    const idx = series.length - 1 - barsBack;
    return idx >= 0 ? series[idx] : null;
  }

  getState(key) {
    return this.stateData[key] ?? null;
  }

  setState(key, value) {
    this.stateData[key] = value;
  }

  addPlot(name, value, options) {
    if (!this.allPlots[name]) {
      this.allPlots[name] = { values: [], options };
    }
    this.allPlots[name].values.push({
      time: this.bar.timestamp,
      value: value
    });
  }

  addMarker(title, options) {
    const marker = {
      time: this.bar.timestamp,
      barIndex: this.barIndex,
      title,
      ...options
    };
    this.markers.push(marker);
    this.allMarkers.push(marker);
  }

  addDrawing(drawing) {
    drawing.barIndex = this.barIndex;
    drawing.time = this.bar.timestamp;
    this.drawings.push(drawing);
    this.allDrawings.push(drawing);
    if (drawing.id) {
      this.drawingMap[drawing.id] = drawing;
    }
  }

  updateDrawing(id, updates) {
    if (this.drawingMap[id]) {
      Object.assign(this.drawingMap[id], updates);
    }
  }

  removeDrawing(id) {
    if (this.drawingMap[id]) {
      this.drawingMap[id]._deleted = true;
      delete this.drawingMap[id];
    }
  }

  addLog(level, message, args) {
    const entry = this.createLogEntry(level, message, args);

    if (Number.isFinite(this.logLimit) && this.logs.length >= this.logLimit) {
      this.droppedLogCount += 1;
      if (level === 'error') {
        this.deferredErrorLog = entry;
      }
      return;
    }

    this.logs.push(entry);
  }

  createLogEntry(level, message, args) {
    let text = String(message ?? '');
    if (args && args.length > 0) {
      for (let i = 0; i < args.length; i++) {
        text = text.replace(`{${i}}`, String(args[i] ?? ''));
      }
    }

    return {
      level,
      message: text,
      barIndex: this.barIndex,
      time: this.bar.timestamp
    };
  }

  getLogs() {
    if (!this.deferredErrorLog) {
      return this.logs;
    }

    if (this.logs.length === 0) {
      return [this.deferredErrorLog];
    }

    const logs = this.logs.slice();
    logs[logs.length - 1] = this.deferredErrorLog;
    return logs;
  }

  getLogMeta() {
    const kept = this.getLogs().length;
    const dropped = this.droppedLogCount;
    return {
      total: kept + dropped,
      kept,
      dropped,
      truncated: dropped > 0
    };
  }
}

export class Interpreter {
  constructor() {
    this.env = new Environment();
    registerBuiltins(this.env);
  }

  execute(code, bars, options = {}) {
    // Parse
    const lexer = new Lexer(code);
    const tokens = lexer.tokenize();
    const parser = new Parser(tokens);
    const ast = parser.parse();

    // Detect script type
    let scriptType = 'indicator';
    let strategyOptions = {};
    for (const node of ast.body) {
      if (node.type === NodeType.DECLARATION) {
        scriptType = node.kind;
        if (node.kind === 'strategy') {
          strategyOptions = this.extractArgs(node.args, null);
        }
      }
    }

    // Setup strategy if needed
    const strategy = scriptType === 'strategy'
      ? new StrategyEngine({ ...strategyOptions, ...options })
      : null;

    // Create execution context
    const ctx = new ExecutionContext(bars, this.env, strategy, {
      maxLogs: options.maxLogs
    });
    ctx.inputValues = options.inputs || {};

    // Setup persistent variables
    const persistentVars = {};
    const varipVars = {};

    // Register strategy functions if strategy script
    if (strategy) {
      this.registerStrategyFunctions(strategy, ctx);
    }

    // Pre-process: extract top-level declarations, function defs, etc.
    const topLevelFuncDefs = [];
    const executableBody = [];

    for (const node of ast.body) {
      if (node.type === NodeType.FUNC_DEF) {
        topLevelFuncDefs.push(node);
      } else {
        executableBody.push(node);
      }
    }

    // Register user functions
    for (const funcDef of topLevelFuncDefs) {
      this.env.userFunctions[funcDef.name] = (args, callCtx) => {
        return this.executeUserFunc(funcDef, args, callCtx || ctx);
      };
    }

    // Bar-by-bar execution
    for (let i = 0; i < bars.length; i++) {
      const bar = bars[i];
      ctx.setBar(bar, i);

      // Set built-in variables
      this.env.setVar('open', bar.open);
      this.env.setVar('high', bar.high);
      this.env.setVar('low', bar.low);
      this.env.setVar('close', bar.close);
      this.env.setVar('volume', bar.volume || 0);
      this.env.setVar('funding', bar.funding || 0);   // backtest-only: Binance perp funding rate, forward-filled. 0 when absent (backward-compatible).
      this.env.setVar('hl2', (bar.high + bar.low) / 2);
      this.env.setVar('hlc3', (bar.high + bar.low + bar.close) / 3);
      this.env.setVar('ohlc4', (bar.open + bar.high + bar.low + bar.close) / 4);
      this.env.setVar('hlcc4', (bar.high + bar.low + bar.close + bar.close) / 4);
      this.env.setVar('bar_index', i);
      this.env.setVar('time', bar.timestamp instanceof Date ? bar.timestamp.getTime() : new Date(bar.timestamp).getTime());
      this.env.setVar('timenow', Date.now());
      this.env.setVar('last_bar_index', bars.length - 1);
      this.env.setVar('barstate.islast', i === bars.length - 1);
      this.env.setVar('barstate.isfirst', i === 0);
      this.env.setVar('barstate.isconfirmed', true);
      this.env.setVar('barstate.isnew', true);

      // Source shorthand
      this.env.setVar('src', bar.close);

      // Strategy properties
      if (strategy) {
        strategy.setBarClose(bar.close);
        const props = strategy.getProperties();
        for (const [k, v] of Object.entries(props)) {
          this.env.setVar(k, v);
        }
      }

      // Execute body
      ctx._flow = null;
      try {
        for (const stmt of executableBody) {
          this.executeNode(stmt, ctx);
          if (ctx._flow !== null) { ctx._flow = null; break; }
        }
      } catch (e) {
        if (e.pineError) {
          ctx.addLog('error', e.message);
        } else {
          ctx.addLog('error', `Runtime error: ${e.message}`);
        }
      }

      // Process strategy orders
      if (strategy) {
        strategy.processBar(bar, i);
      }

      // Push series only for variables already registered in seriesData
      // (built-ins are handled in setBar; user vars are registered on first [n] access via getSeries)
      const sv = ctx.seriesData;
      const vars = this.env.variables;
      for (const name in sv) {
        if (BUILTIN_SERIES.has(name)) continue; // already pushed in setBar
        if (sv[name].length <= i) {             // avoid double-push if getSeries already ran this bar
          const val = vars[name];
          if (typeof val === 'number' || val === null) {
            sv[name].push(val ?? null);
          }
        }
      }
    }

    // Build result
    const result = {
      scriptType,
      plots: ctx.allPlots,
      markers: ctx.allMarkers,
      drawings: ctx.allDrawings.filter(d => !d._deleted),
      logs: ctx.getLogs(),
      logMeta: ctx.getLogMeta(),
      executions: strategy ? strategy.getExecutions() : [],
      performance: strategy ? strategy.getPerformance() : null
    };

    return result;
  }

  registerStrategyFunctions(strategy, ctx) {
    this.env.setFunc('strategy.entry', (args, callCtx) => {
      const id = args[0];
      const direction = args[1] || callCtx?.namedArgs?.direction || 'long';
      const qty = callCtx?.namedArgs?.qty || args[2];
      const limitPrice = callCtx?.namedArgs?.limit || args[3];
      const comment = callCtx?.namedArgs?.comment || args[4];
      strategy.entry(id, direction, qty, limitPrice, comment, (callCtx || ctx).bar);
    });

    this.env.setFunc('strategy.exit', (args, callCtx) => {
      const id = args[0];
      const fromId = callCtx?.namedArgs?.from_entry || args[1];
      const qty = callCtx?.namedArgs?.qty || args[2];
      const profit = callCtx?.namedArgs?.profit;
      const loss = callCtx?.namedArgs?.loss;
      const limitPrice = callCtx?.namedArgs?.limit || args[3];
      const stopPrice = callCtx?.namedArgs?.stop || args[4];
      const comment = callCtx?.namedArgs?.comment || args[5];
      strategy.exit(id, fromId, qty, limitPrice, stopPrice, comment, (callCtx || ctx).bar);
    });

    this.env.setFunc('strategy.close', (args, callCtx) => {
      const id = args[0];
      const comment = callCtx?.namedArgs?.comment || args[1];
      strategy.closePosition(id, comment);
    });

    this.env.setFunc('strategy.close_all', (args, callCtx) => {
      const comment = callCtx?.namedArgs?.comment || args[0];
      strategy.closeAll(comment);
    });

    this.env.setFunc('strategy.order', (args, callCtx) => {
      const id = args[0];
      const direction = args[1] || callCtx?.namedArgs?.direction || 'long';
      const qty = callCtx?.namedArgs?.qty || args[2];
      const limitPrice = callCtx?.namedArgs?.limit || args[3];
      const stopPrice = callCtx?.namedArgs?.stop || args[4];
      const comment = callCtx?.namedArgs?.comment;
      strategy.order(id, direction, qty, limitPrice, stopPrice, comment);
    });

    this.env.setFunc('strategy.cancel', (args) => { strategy.cancel(args[0]); });
    this.env.setFunc('strategy.cancel_all', () => { strategy.cancelAll(); });
  }

  executeNode(node, ctx) {
    if (!node) return null;

    switch (node.type) {
      case NodeType.PROGRAM:
        return this.execProgram(node, ctx);
      case NodeType.DECLARATION:
        return this.execDeclaration(node, ctx);
      case NodeType.VAR_DECL:
        return this.execVarDecl(node, ctx);
      case NodeType.ASSIGN:
        return this.execAssign(node, ctx);
      case NodeType.COMPOUND_ASSIGN:
        return this.execCompoundAssign(node, ctx);
      case NodeType.IF:
        return this.execIf(node, ctx);
      case NodeType.FOR:
        return this.execFor(node, ctx);
      case NodeType.WHILE:
        return this.execWhile(node, ctx);
      case NodeType.SWITCH:
        return this.execSwitch(node, ctx);
      case NodeType.FUNC_DEF:
        return null; // handled in pre-processing
      case NodeType.RETURN:
        ctx._flow = { return: node.value ? this.evalExpr(node.value, ctx) : null };
        return null;
      case NodeType.BREAK:
        ctx._flow = 'break';
        return null;
      case NodeType.CONTINUE:
        ctx._flow = 'continue';
        return null;
      case NodeType.BLOCK:
        return this.execBlock(node.body || [], ctx);
      case NodeType.EXPR_STMT:
        return this.evalExpr(node.expr, ctx);
      case NodeType.TUPLE:
        return this.execTuple(node, ctx);
      default:
        return this.evalExpr(node, ctx);
    }
  }

  execProgram(node, ctx) {
    let result = null;
    for (const stmt of node.body) {
      result = this.executeNode(stmt, ctx);
    }
    return result;
  }

  execDeclaration(node, ctx) {
    // indicator() or strategy() — extract settings
    return null;
  }

  execVarDecl(node, ctx) {
    const value = this.evalExpr(node.value, ctx);

    if (node.persistent || node.varip) {
      // var/varip — only initialize on first bar
      if (ctx.barIndex === 0 || !this.env.hasVar(node.name)) {
        this.env.setVar(node.name, value);
      }
    } else {
      this.env.setVar(node.name, value);
    }
    return value;
  }

  execAssign(node, ctx) {
    const value = this.evalExpr(node.value, ctx);

    if (node.target.type === NodeType.VARIABLE) {
      this.env.setVar(node.target.name, value);
    } else if (node.target.type === NodeType.MEMBER) {
      // Object property assignment
      const obj = this.evalExpr(node.target.object, ctx);
      if (obj && typeof obj === 'object') {
        obj[node.target.property] = value;
      }
    }
    return value;
  }

  execCompoundAssign(node, ctx) {
    const current = this.evalExpr(node.target, ctx);
    const operand = this.evalExpr(node.value, ctx);
    let result;

    switch (node.op) {
      case '+=': result = (current || 0) + operand; break;
      case '-=': result = (current || 0) - operand; break;
      case '*=': result = (current || 0) * operand; break;
      case '/=': result = operand !== 0 ? (current || 0) / operand : null; break;
      default: result = operand;
    }

    if (node.target.type === NodeType.VARIABLE) {
      this.env.setVar(node.target.name, result);
    }
    return result;
  }

  execIf(node, ctx) {
    const condition = this.evalExpr(node.condition, ctx);
    if (this.isTruthy(condition)) {
      return this.execBlock(node.body, ctx);
    } else if (node.elseBody) {
      return this.execBlock(node.elseBody, ctx);
    }
    return null;
  }

  execFor(node, ctx) {
    if (node.kind === 'range') {
      const start = Math.floor(this.evalExpr(node.start, ctx));
      const end = Math.floor(this.evalExpr(node.end, ctx));
      const step = node.step ? Math.floor(this.evalExpr(node.step, ctx)) : (start <= end ? 1 : -1);

      let result = null;
      if (step > 0) {
        for (let i = start; i <= end; i += step) {
          this.env.setVar(node.varName, i);
          result = this.execBlock(node.body, ctx);
          if (ctx._flow === 'break') { ctx._flow = null; break; }
          if (ctx._flow === 'continue') { ctx._flow = null; continue; }
          if (ctx._flow !== null) return result;
        }
      } else {
        for (let i = start; i >= end; i += step) {
          this.env.setVar(node.varName, i);
          result = this.execBlock(node.body, ctx);
          if (ctx._flow === 'break') { ctx._flow = null; break; }
          if (ctx._flow === 'continue') { ctx._flow = null; continue; }
          if (ctx._flow !== null) return result;
        }
      }
      return result;
    } else if (node.kind === 'in') {
      const collection = this.evalExpr(node.collection, ctx);
      if (!Array.isArray(collection)) return null;

      let result = null;
      for (const item of collection) {
        this.env.setVar(node.varName, item);
        result = this.execBlock(node.body, ctx);
        if (ctx._flow === 'break') { ctx._flow = null; break; }
        if (ctx._flow === 'continue') { ctx._flow = null; continue; }
        if (ctx._flow !== null) return result;
      }
      return result;
    }
    return null;
  }

  execWhile(node, ctx) {
    let result = null;
    let guard = 0;
    const MAX_ITER = 100000;

    while (this.isTruthy(this.evalExpr(node.condition, ctx)) && guard++ < MAX_ITER) {
      result = this.execBlock(node.body, ctx);
      if (ctx._flow === 'break') { ctx._flow = null; break; }
      if (ctx._flow === 'continue') { ctx._flow = null; continue; }
      if (ctx._flow !== null) return result;
    }
    return result;
  }

  execSwitch(node, ctx) {
    const switchVal = node.expr ? this.evalExpr(node.expr, ctx) : null;

    for (const c of node.cases) {
      if (c.isDefault) {
        return this.execBlock(c.body, ctx);
      }
      const caseVal = this.evalExpr(c.value, ctx);
      if (switchVal !== null && caseVal === switchVal) {
        return this.execBlock(c.body, ctx);
      } else if (switchVal === null && this.isTruthy(caseVal)) {
        return this.execBlock(c.body, ctx);
      }
    }
    return null;
  }

  execTuple(node, ctx) {
    const value = this.evalExpr(node.value, ctx);
    if (Array.isArray(value)) {
      for (let i = 0; i < node.names.length && i < value.length; i++) {
        this.env.setVar(node.names[i], value[i]);
      }
    }
    return value;
  }

  execBlock(stmts, ctx) {
    let result = null;
    for (const stmt of stmts) {
      result = this.executeNode(stmt, ctx);
      if (ctx._flow !== null) return result;
    }
    return result;
  }

  // ---- Expression Evaluation ----

  evalExpr(node, ctx) {
    if (!node) return null;

    switch (node.type) {
      case NodeType.LITERAL:
        return node.value;

      case NodeType.VARIABLE:
        return this.evalVariable(node, ctx);

      case NodeType.BINARY:
        return this.evalBinary(node, ctx);

      case NodeType.UNARY:
        return this.evalUnary(node, ctx);

      case NodeType.TERNARY:
        return this.isTruthy(this.evalExpr(node.condition, ctx))
          ? this.evalExpr(node.consequent, ctx)
          : this.evalExpr(node.alternate, ctx);

      case NodeType.CALL:
        return this.evalCall(node, ctx);

      case NodeType.INDEX:
        return this.evalIndex(node, ctx);

      case NodeType.MEMBER:
        return this.evalMember(node, ctx);

      case NodeType.GROUP:
        return this.evalExpr(node.expr, ctx);

      case NodeType.RETURN:
        ctx._flow = { return: node.value ? this.evalExpr(node.value, ctx) : null };
        return null;

      case NodeType.BREAK:
        ctx._flow = 'break';
        return null;

      case NodeType.CONTINUE:
        ctx._flow = 'continue';
        return null;

      default:
        return null;
    }
  }

  evalVariable(node, ctx) {
    const name = node.name;
    // Direct property access avoids extra method calls — hot path optimization
    const vars = this.env.variables;
    if (name in vars) return vars[name];
    const consts = this.env.constants;
    if (name in consts) return consts[name];
    return null;
  }

  evalBinary(node, ctx) {
    // Short-circuit evaluation for boolean operators
    if (node.op === 'and') {
      const left = this.evalExpr(node.left, ctx);
      if (!this.isTruthy(left)) return false;
      return this.isTruthy(this.evalExpr(node.right, ctx));
    }
    if (node.op === 'or') {
      const left = this.evalExpr(node.left, ctx);
      if (this.isTruthy(left)) return true;
      return this.isTruthy(this.evalExpr(node.right, ctx));
    }
    const left = this.evalExpr(node.left, ctx);
    const right = this.evalExpr(node.right, ctx);

    switch (node.op) {
      case '+':
        if (typeof left === 'string' || typeof right === 'string')
          return String(left ?? '') + String(right ?? '');
        return (left ?? 0) + (right ?? 0);
      case '-': return (left ?? 0) - (right ?? 0);
      case '*': return (left ?? 0) * (right ?? 0);
      case '/': return right !== 0 ? (left ?? 0) / right : null;
      case '%': return right !== 0 ? (left ?? 0) % right : null;
      case '==': return left === right;
      case '!=': return left !== right;
      case '<': return left !== null && right !== null ? left < right : false;
      case '>': return left !== null && right !== null ? left > right : false;
      case '<=': return left !== null && right !== null ? left <= right : false;
      case '>=': return left !== null && right !== null ? left >= right : false;
      case 'and': return this.isTruthy(left) && this.isTruthy(right);
      case 'or': return this.isTruthy(left) || this.isTruthy(right);
      default: return null;
    }
  }

  evalUnary(node, ctx) {
    const operand = this.evalExpr(node.operand, ctx);
    switch (node.op) {
      case '-': return operand === null ? null : -operand;
      case 'not': return !this.isTruthy(operand);
      case '!': return !this.isTruthy(operand);
      default: return operand;
    }
  }

  evalCall(node, ctx) {
    // Cache function name on node (computed once, reused every bar)
    let funcName = node._funcName;
    if (funcName === undefined) {
      if (node.callee.type === NodeType.VARIABLE) {
        funcName = node.callee.name;
      } else if (node.callee.type === NodeType.MEMBER) {
        funcName = this.getMemberName(node.callee);
      } else {
        return null;
      }
      node._funcName = funcName;
    }

    // Evaluate arguments
    const args = [];
    const namedArgs = {};

    if (node.args) {
      for (const arg of (node.args.positional || [])) {
        args.push(this.evalExpr(arg, ctx));
      }
      for (const [key, val] of Object.entries(node.args.named || {})) {
        namedArgs[key] = this.evalExpr(val, ctx);
      }
    }

    // Handle input functions — check for user overrides
    if (funcName.charCodeAt(0) === 105 && funcName.startsWith('input')) {
      // Title can be passed as named arg OR as positional args[1] (most Pine calls use positional)
      const title = namedArgs.title || args[1] || namedArgs.tooltip || `input_${ctx.plotCount}`;
      if (ctx.inputValues && title in ctx.inputValues) {
        return ctx.inputValues[title];
      }
      return namedArgs.defval !== undefined ? namedArgs.defval : args[0];
    }

    // Set source tracking keys (cached on node)
    if (node._sourceKey === undefined) {
      node._sourceKey = this.getArgSourceKey(node.args?.positional?.[0]);
      node._sourceKey2 = node.args?.positional?.[1]
        ? this.getArgSourceKey(node.args.positional[1])
        : null;
    }
    args._sourceKey = node._sourceKey;
    if (node._sourceKey2) args._sourceKey2 = node._sourceKey2;

    // Cache callId string on node
    const callId = node._callId || (node._callId = `${funcName}_L${node.line || 0}`);
    args._callId = callId;

    // Call built-in or user function — direct lookup avoids double-check
    const prevNamedArgs = ctx.namedArgs;
    ctx.namedArgs = namedArgs;

    let result;
    const fn = this.env.functions[funcName] || this.env.userFunctions[funcName];
    if (fn) {
      result = fn(args, ctx);
    } else {
      // Try without namespace (cache shortName on node)
      const shortName = node._shortName || (node._shortName = funcName.split('.').pop());
      const fn2 = this.env.functions[shortName] || this.env.userFunctions[shortName];
      if (fn2) {
        result = fn2(args, ctx);
      } else {
        ctx.addLog('warning', `Unknown function: ${funcName}`);
        result = null;
      }
    }

    ctx.namedArgs = prevNamedArgs;

    // Store in series for historical reference func()[n]
    if (result !== undefined && result !== null && typeof result === 'number') {
      ctx.pushSeries(callId, result);
    }

    return result;
  }

  evalIndex(node, ctx) {
    // series[n] — historical reference
    let name = node.object.type === NodeType.VARIABLE ? node.object.name : null;
    if (!name && node.object.type === NodeType.CALL) {
      name = node.object._callId;
    }
    const index = this.evalExpr(node.index, ctx);

    if (name && typeof index === 'number') {
      // Look up in series data
      return ctx.getSeriesValue(name, index);
    }

    // Array index
    const obj = this.evalExpr(node.object, ctx);
    if (Array.isArray(obj)) {
      return obj[index] ?? null;
    }

    return null;
  }

  evalMember(node, ctx) {
    const name = this.getMemberName(node);
    // Try as a constant/variable first
    if (this.env.hasVar(name)) return this.env.getVar(name);
    if (name in this.env.constants) return this.env.constants[name];

    // Try evaluating the object
    const obj = this.evalExpr(node.object, ctx);
    if (obj && typeof obj === 'object') {
      return obj[node.property] ?? null;
    }

    return null;
  }

  getMemberName(node) {
    if (node._memberName !== undefined) return node._memberName;
    if (node.type === NodeType.MEMBER) {
      const objName = node.object.type === NodeType.VARIABLE
        ? node.object.name
        : this.getMemberName(node.object);
      return (node._memberName = `${objName}.${node.property}`);
    }
    return (node._memberName = node.name || '');
  }

  getArgSourceKey(argNode) {
    if (!argNode) return '_arg';
    if (argNode.type === NodeType.VARIABLE) return argNode.name;
    return `_expr_L${argNode.line || 0}`;
  }

  executeUserFunc(funcDef, args, ctx) {
    // Save current variables
    const savedVars = {};
    for (const param of funcDef.params) {
      if (this.env.hasVar(param.name)) {
        savedVars[param.name] = this.env.getVar(param.name);
      }
    }

    // Bind parameters
    for (let i = 0; i < funcDef.params.length; i++) {
      const param = funcDef.params[i];
      const value = args[i] !== undefined ? args[i]
        : (ctx.namedArgs && ctx.namedArgs[param.name] !== undefined ? ctx.namedArgs[param.name]
        : (param.default ? this.evalExpr(param.default, ctx) : null));
      this.env.setVar(param.name, value);
    }

    // Execute function body
    let result = this.execBlock(funcDef.body, ctx);

    // Handle return signal
    if (ctx._flow !== null && typeof ctx._flow === 'object' && 'return' in ctx._flow) {
      result = ctx._flow.return;
      ctx._flow = null;
    }

    // Restore variables
    for (const [name, val] of Object.entries(savedVars)) {
      this.env.setVar(name, val);
    }

    return result;
  }

  // Evaluate a node that may be a literal or a builtin constant (e.g. strategy.commission.cash_per_contract)
  // Used when no execution context exists yet (strategy declaration parsing).
  evalStaticNode(node) {
    if (!node) return undefined;
    if (node.type === NodeType.LITERAL) return node.value;
    if (node.type === NodeType.VARIABLE) {
      return this.env.getVar(node.name);
    }
    if (node.type === NodeType.MEMBER) {
      // Reconstruct dotted name: obj.prop or obj.prop.subprop
      const parts = [];
      let cur = node;
      while (cur && cur.type === NodeType.MEMBER) {
        parts.unshift(cur.property);
        cur = cur.object;
      }
      if (cur && cur.type === NodeType.VARIABLE) parts.unshift(cur.name);
      const name = parts.join('.');
      return this.env.getVar(name);
    }
    return undefined;
  }

  extractArgs(argList, ctx) {
    if (!argList) return {};
    const result = {};
    if (argList.positional) {
      for (let i = 0; i < argList.positional.length; i++) {
        const val = ctx ? this.evalExpr(argList.positional[i], ctx) : this.evalStaticNode(argList.positional[i]);
        result[`arg${i}`] = val;
      }
    }
    if (argList.named) {
      for (const [k, v] of Object.entries(argList.named)) {
        result[k] = ctx ? this.evalExpr(v, ctx) : this.evalStaticNode(v);
      }
    }
    return result;
  }

  isTruthy(value) {
    if (value === null || value === undefined) return false;
    if (value === false) return false;
    if (value === 0) return false;
    if (typeof value === 'number' && isNaN(value)) return false;
    return true;
  }
}
