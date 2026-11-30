/**
 * Pine Script Parser
 * Recursive descent parser producing an AST from token stream.
 */

import { TokenType } from './lexer.js';

// AST Node Types
export const NodeType = {
  PROGRAM: 'Program',
  DECLARATION: 'Declaration',        // indicator()/strategy() call at top
  VAR_DECL: 'VarDecl',
  ASSIGN: 'Assign',
  COMPOUND_ASSIGN: 'CompoundAssign',
  IF: 'If',
  FOR: 'For',
  WHILE: 'While',
  SWITCH: 'Switch',
  FUNC_DEF: 'FuncDef',
  RETURN: 'Return',
  BREAK: 'Break',
  CONTINUE: 'Continue',
  BLOCK: 'Block',
  EXPR_STMT: 'ExprStmt',
  // Expressions
  BINARY: 'Binary',
  UNARY: 'Unary',
  TERNARY: 'Ternary',
  CALL: 'Call',
  INDEX: 'Index',                    // series[n] historical reference
  MEMBER: 'Member',                  // object.field
  LITERAL: 'Literal',
  VARIABLE: 'Variable',
  GROUP: 'Group',
  TUPLE: 'Tuple',                    // [a, b] = func()
};

class ParseError extends Error {
  constructor(message, token) {
    super(`Parse error at line ${token?.line}:${token?.col}: ${message}`);
    this.token = token;
  }
}

export class Parser {
  constructor(tokens) {
    this.tokens = tokens.filter(t => t.type !== TokenType.COMMENT);
    this.pos = 0;
  }

  peek() {
    return this.tokens[this.pos] || new (Object.getPrototypeOf(this.tokens[0] || {}).constructor || Object)(TokenType.EOF, '', 0, 0);
  }

  peekType() {
    return this.tokens[this.pos]?.type || TokenType.EOF;
  }

  advance() {
    const t = this.tokens[this.pos];
    this.pos++;
    return t;
  }

  expect(type, value) {
    const t = this.peek();
    if (t.type !== type || (value !== undefined && t.value !== value)) {
      throw new ParseError(`Expected ${type}${value !== undefined ? ` '${value}'` : ''}, got ${t.type} '${t.value}'`, t);
    }
    return this.advance();
  }

  match(type, value) {
    const t = this.peek();
    if (t.type === type && (value === undefined || t.value === value)) {
      return this.advance();
    }
    return null;
  }

  skipNewlines() {
    while (this.peekType() === TokenType.NEWLINE) this.advance();
  }

  parse() {
    const body = [];
    this.skipNewlines();

    while (this.peekType() !== TokenType.EOF) {
      try {
        const stmt = this.parseStatement();
        if (stmt) body.push(stmt);
      } catch (e) {
        // Skip to next line on error
        console.warn('Parse warning:', e.message);
        while (this.peekType() !== TokenType.NEWLINE && this.peekType() !== TokenType.EOF) {
          this.advance();
        }
        this.skipNewlines();
      }
      this.skipNewlines();
    }

    return { type: NodeType.PROGRAM, body };
  }

  parseStatement() {
    const t = this.peek();

    // directive declaration: indicator() or strategy()
    if (t.type === TokenType.KEYWORD && (t.value === 'indicator' || t.value === 'strategy')) {
      return this.parseDeclaration();
    }

    // var/varip declaration
    if (t.type === TokenType.KEYWORD && (t.value === 'var' || t.value === 'varip')) {
      return this.parseVarDecl();
    }

    // Type-prefixed declarations: float x = ..., int y = ...
    // But only if followed by IDENTIFIER (not DOT or LPAREN, which means it's a namespace like color.blue)
    if (t.type === TokenType.TYPE) {
      const next = this.tokens[this.pos + 1];
      if (next && next.type === TokenType.IDENTIFIER) {
        return this.parseTypedVarDecl();
      }
      // Otherwise fall through to expression statement
    }

    // if statement
    if (t.type === TokenType.KEYWORD && t.value === 'if') {
      return this.parseIf();
    }

    // for loop
    if (t.type === TokenType.KEYWORD && t.value === 'for') {
      return this.parseFor();
    }

    // while loop
    if (t.type === TokenType.KEYWORD && t.value === 'while') {
      return this.parseWhile();
    }

    // switch
    if (t.type === TokenType.KEYWORD && t.value === 'switch') {
      return this.parseSwitch();
    }

    // function definition: name(params) =>
    if (t.type === TokenType.IDENTIFIER && this.isFuncDef()) {
      return this.parseFuncDef();
    }

    // Tuple assignment: [a, b] = func()
    if (t.type === TokenType.LBRACKET) {
      return this.parseTupleAssign();
    }

    // Expression statement / assignment
    return this.parseExpressionStatement();
  }

  parseDeclaration() {
    const keyword = this.advance(); // indicator or strategy
    this.expect(TokenType.LPAREN);
    const args = this.parseArgList();
    this.expect(TokenType.RPAREN);
    this.match(TokenType.NEWLINE);
    return { type: NodeType.DECLARATION, kind: keyword.value, args, line: keyword.line };
  }

  parseVarDecl() {
    const kw = this.advance(); // var or varip
    const persistent = kw.value === 'var' || kw.value === 'varip';
    const varip = kw.value === 'varip';

    // optional type, with optional array suffix: float, int[], box[], etc.
    let varType = null;
    if (this.peekType() === TokenType.TYPE) {
      varType = this.advance().value;
      // Consume [] array type suffix if present
      if (this.peekType() === TokenType.LBRACKET) {
        const afterBracket = this.tokens[this.pos + 1];
        if (afterBracket && afterBracket.type === TokenType.RBRACKET) {
          this.advance(); // [
          this.advance(); // ]
          varType = varType + '[]';
        }
      }
    }

    const name = this.expect(TokenType.IDENTIFIER).value;
    this.expect(TokenType.ASSIGN);
    const value = this.parseExpression();
    this.match(TokenType.NEWLINE);

    return { type: NodeType.VAR_DECL, name, value, varType, persistent, varip, line: kw.line };
  }

  parseTypedVarDecl() {
    const typeToken = this.advance();
    const varType = typeToken.value;

    const name = this.expect(TokenType.IDENTIFIER).value;

    if (this.match(TokenType.ASSIGN)) {
      const value = this.parseExpression();
      this.match(TokenType.NEWLINE);
      return { type: NodeType.VAR_DECL, name, value, varType, persistent: false, varip: false, line: typeToken.line };
    }

    this.match(TokenType.NEWLINE);
    return { type: NodeType.VAR_DECL, name, value: { type: NodeType.LITERAL, value: null, dataType: 'na' }, varType, persistent: false, varip: false, line: typeToken.line };
  }

  parseIf() {
    const kw = this.advance(); // if
    const condition = this.parseExpression();
    this.match(TokenType.NEWLINE);
    const body = this.parseBlock();

    let elseBody = null;
    this.skipNewlines();
    if (this.peekType() === TokenType.KEYWORD && this.peek().value === 'else') {
      this.advance();
      if (this.peekType() === TokenType.KEYWORD && this.peek().value === 'if') {
        elseBody = [this.parseIf()];
      } else {
        this.match(TokenType.NEWLINE);
        elseBody = this.parseBlock();
      }
    }

    return { type: NodeType.IF, condition, body, elseBody, line: kw.line };
  }

  parseFor() {
    const kw = this.advance(); // for
    const varName = this.expect(TokenType.IDENTIFIER).value;

    if (this.match(TokenType.ASSIGN)) {
      // for i = start to end [by step]
      const start = this.parseExpression();
      this.expect(TokenType.KEYWORD, 'to');
      const end = this.parseExpression();
      let step = null;
      if (this.peekType() === TokenType.KEYWORD && this.peek().value === 'by') {
        this.advance();
        step = this.parseExpression();
      }
      this.match(TokenType.NEWLINE);
      const body = this.parseBlock();
      return { type: NodeType.FOR, varName, start, end, step, body, kind: 'range', line: kw.line };
    } else if (this.peekType() === TokenType.KEYWORD && this.peek().value === 'in') {
      // for x in collection
      this.advance();
      const collection = this.parseExpression();
      this.match(TokenType.NEWLINE);
      const body = this.parseBlock();
      return { type: NodeType.FOR, varName, collection, body, kind: 'in', line: kw.line };
    }

    throw new ParseError('Invalid for loop syntax', kw);
  }

  parseWhile() {
    const kw = this.advance(); // while
    const condition = this.parseExpression();
    this.match(TokenType.NEWLINE);
    const body = this.parseBlock();
    return { type: NodeType.WHILE, condition, body, line: kw.line };
  }

  parseSwitch() {
    const kw = this.advance(); // switch
    let expr = null;
    if (this.peekType() !== TokenType.NEWLINE) {
      expr = this.parseExpression();
    }
    this.match(TokenType.NEWLINE);

    const cases = [];
    if (this.match(TokenType.INDENT)) {
      while (this.peekType() !== TokenType.DEDENT && this.peekType() !== TokenType.EOF) {
        this.skipNewlines();
        if (this.peekType() === TokenType.DEDENT || this.peekType() === TokenType.EOF) break;

        if (this.peekType() === TokenType.KEYWORD && this.peek().value === 'default') {
          this.advance();
          this.match(TokenType.ARROW);
          this.match(TokenType.NEWLINE);
          const body = this.parseBlock();
          cases.push({ value: null, body, isDefault: true });
        } else {
          const value = this.parseExpression();
          this.match(TokenType.ARROW);
          this.match(TokenType.NEWLINE);
          const body = this.parseBlock();
          cases.push({ value, body, isDefault: false });
        }
        this.skipNewlines();
      }
      this.match(TokenType.DEDENT);
    }

    return { type: NodeType.SWITCH, expr, cases, line: kw.line };
  }

  isFuncDef() {
    // Look ahead to see if this is funcName(params) => or funcName(params) \n indent
    let i = this.pos + 1;
    if (this.tokens[i]?.type !== TokenType.LPAREN) return false;
    let depth = 1;
    i++;
    while (i < this.tokens.length && depth > 0) {
      if (this.tokens[i].type === TokenType.LPAREN) depth++;
      if (this.tokens[i].type === TokenType.RPAREN) depth--;
      i++;
    }
    // After closing paren, should be => or newline+indent
    while (i < this.tokens.length && this.tokens[i].type === TokenType.NEWLINE) i++;
    return this.tokens[i]?.type === TokenType.ARROW ||
           this.tokens[i]?.type === TokenType.INDENT;
  }

  parseFuncDef() {
    const name = this.advance().value;
    this.expect(TokenType.LPAREN);
    const params = [];
    while (this.peekType() !== TokenType.RPAREN && this.peekType() !== TokenType.EOF) {
      const paramName = this.expect(TokenType.IDENTIFIER).value;
      let defaultVal = null;
      if (this.match(TokenType.ASSIGN)) {
        defaultVal = this.parseExpression();
      }
      params.push({ name: paramName, default: defaultVal });
      if (!this.match(TokenType.COMMA)) break;
    }
    this.expect(TokenType.RPAREN);

    let body;
    if (this.match(TokenType.ARROW)) {
      // `=>` may be followed by a single expression (inline) or a NEWLINE+INDENT block.
      // Detect block-style: skip NEWLINEs and look for INDENT before parsing anything.
      let isBlock = false;
      if (this.peekType() === TokenType.NEWLINE) {
        let i = this.pos;
        while (i < this.tokens.length && this.tokens[i].type === TokenType.NEWLINE) i++;
        if (this.tokens[i]?.type === TokenType.INDENT) isBlock = true;
      }
      if (isBlock) {
        this.match(TokenType.NEWLINE);
        body = this.parseBlock();
      } else {
        // Single expression function
        const expr = this.parseExpression();
        this.match(TokenType.NEWLINE);
        body = [{ type: NodeType.RETURN, value: expr }];
      }
    } else {
      this.match(TokenType.NEWLINE);
      body = this.parseBlock();
    }

    return { type: NodeType.FUNC_DEF, name, params, body, line: this.peek().line };
  }

  parseTupleAssign() {
    this.advance(); // [
    const names = [];
    while (this.peekType() !== TokenType.RBRACKET && this.peekType() !== TokenType.EOF) {
      names.push(this.expect(TokenType.IDENTIFIER).value);
      if (!this.match(TokenType.COMMA)) break;
    }
    this.expect(TokenType.RBRACKET);
    this.expect(TokenType.ASSIGN);
    const value = this.parseExpression();
    this.match(TokenType.NEWLINE);
    return { type: NodeType.TUPLE, names, value, line: this.peek().line };
  }

  parseBlock() {
    const stmts = [];
    if (this.match(TokenType.INDENT)) {
      while (this.peekType() !== TokenType.DEDENT && this.peekType() !== TokenType.EOF) {
        this.skipNewlines();
        if (this.peekType() === TokenType.DEDENT || this.peekType() === TokenType.EOF) break;
        const stmt = this.parseStatement();
        if (stmt) stmts.push(stmt);
        this.skipNewlines();
      }
      this.match(TokenType.DEDENT);
    } else {
      // Single line body (for single-line if/for etc.)
      const stmt = this.parseStatement();
      if (stmt) stmts.push(stmt);
    }
    return stmts;
  }

  parseExpressionStatement() {
    const expr = this.parseExpression();

    // Check for assignment
    if (expr.type === NodeType.VARIABLE || expr.type === NodeType.MEMBER) {
      if (this.match(TokenType.ASSIGN)) {
        const value = this.parseExpression();
        this.match(TokenType.NEWLINE);
        return { type: NodeType.ASSIGN, target: expr, value, line: expr.line || this.peek().line };
      }
      if (this.match(TokenType.WALRUS)) {
        const value = this.parseExpression();
        this.match(TokenType.NEWLINE);
        return { type: NodeType.ASSIGN, target: expr, value, reassign: true, line: expr.line || this.peek().line };
      }
      const compoundOp =
        this.match(TokenType.PLUS_ASSIGN) ||
        this.match(TokenType.MINUS_ASSIGN) ||
        this.match(TokenType.STAR_ASSIGN) ||
        this.match(TokenType.SLASH_ASSIGN);
      if (compoundOp) {
        const value = this.parseExpression();
        this.match(TokenType.NEWLINE);
        return { type: NodeType.COMPOUND_ASSIGN, target: expr, op: compoundOp.value, value, line: expr.line || this.peek().line };
      }
    }

    this.match(TokenType.NEWLINE);
    return { type: NodeType.EXPR_STMT, expr, line: expr.line || this.peek().line };
  }

  // ---- Expression parsing (precedence climbing) ----

  parseExpression() {
    return this.parseTernary();
  }

  parseTernary() {
    let expr = this.parseOr();
    if (this.match(TokenType.QUESTION)) {
      const consequent = this.parseExpression();
      this.expect(TokenType.COLON);
      const alternate = this.parseExpression();
      return { type: NodeType.TERNARY, condition: expr, consequent, alternate };
    }
    return expr;
  }

  parseOr() {
    let left = this.parseAnd();
    while (this.peekType() === TokenType.OR) {
      const op = this.advance();
      const right = this.parseAnd();
      left = { type: NodeType.BINARY, op: 'or', left, right, line: op.line };
    }
    return left;
  }

  parseAnd() {
    let left = this.parseNot();
    while (this.peekType() === TokenType.AND) {
      const op = this.advance();
      const right = this.parseNot();
      left = { type: NodeType.BINARY, op: 'and', left, right, line: op.line };
    }
    return left;
  }

  parseNot() {
    if (this.peekType() === TokenType.NOT) {
      const op = this.advance();
      const operand = this.parseNot();
      return { type: NodeType.UNARY, op: 'not', operand, line: op.line };
    }
    return this.parseComparison();
  }

  parseComparison() {
    let left = this.parseAddition();
    const compOps = [TokenType.EQ, TokenType.NEQ, TokenType.LT, TokenType.GT, TokenType.LTE, TokenType.GTE];
    while (compOps.includes(this.peekType())) {
      const op = this.advance();
      const right = this.parseAddition();
      left = { type: NodeType.BINARY, op: op.value, left, right, line: op.line };
    }
    return left;
  }

  parseAddition() {
    let left = this.parseMultiplication();
    while (this.peekType() === TokenType.PLUS || this.peekType() === TokenType.MINUS) {
      const op = this.advance();
      const right = this.parseMultiplication();
      left = { type: NodeType.BINARY, op: op.value, left, right, line: op.line };
    }
    return left;
  }

  parseMultiplication() {
    let left = this.parseUnary();
    while (this.peekType() === TokenType.STAR || this.peekType() === TokenType.SLASH || this.peekType() === TokenType.PERCENT) {
      const op = this.advance();
      const right = this.parseUnary();
      left = { type: NodeType.BINARY, op: op.value, left, right, line: op.line };
    }
    return left;
  }

  parseUnary() {
    if (this.peekType() === TokenType.MINUS) {
      const op = this.advance();
      const operand = this.parseUnary();
      return { type: NodeType.UNARY, op: '-', operand, line: op.line };
    }
    if (this.peekType() === TokenType.PLUS) {
      this.advance();
      return this.parseUnary();
    }
    return this.parsePostfix();
  }

  parsePostfix() {
    let expr = this.parsePrimary();

    while (true) {
      if (this.peekType() === TokenType.LBRACKET) {
        this.advance();
        const index = this.parseExpression();
        this.expect(TokenType.RBRACKET);
        expr = { type: NodeType.INDEX, object: expr, index, line: expr.line };
      } else if (this.peekType() === TokenType.LPAREN) {
        this.advance();
        const args = this.parseArgList();
        this.expect(TokenType.RPAREN);
        expr = { type: NodeType.CALL, callee: expr, args, line: expr.line };
      } else if (this.peekType() === TokenType.DOT) {
        this.advance();
        const prop = this.expect(TokenType.IDENTIFIER).value;
        expr = { type: NodeType.MEMBER, object: expr, property: prop, line: expr.line };
      } else {
        break;
      }
    }

    return expr;
  }

  parsePrimary() {
    const t = this.peek();

    if (t.type === TokenType.NUMBER) {
      this.advance();
      return { type: NodeType.LITERAL, value: t.value, dataType: 'number', line: t.line };
    }

    if (t.type === TokenType.STRING) {
      this.advance();
      return { type: NodeType.LITERAL, value: t.value, dataType: 'string', line: t.line };
    }

    if (t.type === TokenType.BOOL) {
      this.advance();
      return { type: NodeType.LITERAL, value: t.value, dataType: 'bool', line: t.line };
    }

    if (t.type === TokenType.NA) {
      this.advance();
      // If followed by '(', treat as function call na(expr) rather than the na literal
      if (this.peekType() === TokenType.LPAREN) {
        return { type: NodeType.VARIABLE, name: 'na', line: t.line };
      }
      return { type: NodeType.LITERAL, value: null, dataType: 'na', line: t.line };
    }

    if (t.type === TokenType.COLOR) {
      this.advance();
      return { type: NodeType.LITERAL, value: t.value, dataType: 'color', line: t.line };
    }

    if (t.type === TokenType.IDENTIFIER) {
      this.advance();
      return { type: NodeType.VARIABLE, name: t.value, line: t.line };
    }

    // Handle TYPE tokens used as identifiers (e.g. color.blue, color.red, int used as variable)
    if (t.type === TokenType.TYPE) {
      this.advance();
      return { type: NodeType.VARIABLE, name: t.value, line: t.line };
    }

    // Handle keyword identifiers used as function calls (indicator, strategy)
    if (t.type === TokenType.KEYWORD && (t.value === 'indicator' || t.value === 'strategy')) {
      this.advance();
      return { type: NodeType.VARIABLE, name: t.value, line: t.line };
    }

    if (t.type === TokenType.KEYWORD && (t.value === 'return')) {
      this.advance();
      let value = null;
      if (this.peekType() !== TokenType.NEWLINE && this.peekType() !== TokenType.EOF) {
        value = this.parseExpression();
      }
      return { type: NodeType.RETURN, value, line: t.line };
    }

    if (t.type === TokenType.KEYWORD && t.value === 'break') {
      this.advance();
      return { type: NodeType.BREAK, line: t.line };
    }

    if (t.type === TokenType.KEYWORD && t.value === 'continue') {
      this.advance();
      return { type: NodeType.CONTINUE, line: t.line };
    }

    if (t.type === TokenType.LPAREN) {
      this.advance();
      const expr = this.parseExpression();
      this.expect(TokenType.RPAREN);
      return { type: NodeType.GROUP, expr, line: t.line };
    }

    // If we can't parse, create a literal null and move on
    this.advance();
    return { type: NodeType.LITERAL, value: null, dataType: 'na', line: t.line };
  }

  skipArgWhitespace() {
    // Skip NEWLINE, INDENT, DEDENT tokens inside parentheses (implicit line continuation)
    while (
      this.peekType() === TokenType.NEWLINE ||
      this.peekType() === TokenType.INDENT ||
      this.peekType() === TokenType.DEDENT
    ) this.advance();
  }

  parseArgList() {
    const args = [];
    const namedArgs = {};
    let hasNamed = false;

    this.skipArgWhitespace();

    while (this.peekType() !== TokenType.RPAREN && this.peekType() !== TokenType.EOF) {
      this.skipArgWhitespace();
      if (this.peekType() === TokenType.RPAREN || this.peekType() === TokenType.EOF) break;

      // Check for named argument: name = value
      // Named args can use IDENTIFIER or TYPE tokens as keys (e.g. color=color.blue)
      if (this.peekType() === TokenType.IDENTIFIER || this.peekType() === TokenType.TYPE) {
        const saved = this.pos;
        const name = this.advance();
        if (this.match(TokenType.ASSIGN)) {
          const value = this.parseExpression();
          namedArgs[name.value] = value;
          hasNamed = true;
          if (!this.match(TokenType.COMMA)) break;
          this.skipArgWhitespace();
          continue;
        } else {
          // Backtrack — not a named arg
          this.pos = saved;
        }
      }

      const expr = this.parseExpression();
      args.push(expr);
      if (!this.match(TokenType.COMMA)) break;
      this.skipArgWhitespace();
    }

    return { positional: args, named: namedArgs };
  }
}
