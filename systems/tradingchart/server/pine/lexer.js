/**
 * Pine Script Lexer
 * Tokenizes Pine Script source code into a stream of tokens.
 */

export const TokenType = {
  // Literals
  NUMBER: 'NUMBER',
  STRING: 'STRING',
  BOOL: 'BOOL',
  COLOR: 'COLOR',
  NA: 'NA',

  // Identifiers & Keywords
  IDENTIFIER: 'IDENTIFIER',
  KEYWORD: 'KEYWORD',
  TYPE: 'TYPE',

  // Operators
  PLUS: 'PLUS', MINUS: 'MINUS', STAR: 'STAR', SLASH: 'SLASH', PERCENT: 'PERCENT',
  EQ: 'EQ', NEQ: 'NEQ', LT: 'LT', GT: 'GT', LTE: 'LTE', GTE: 'GTE',
  AND: 'AND', OR: 'OR', NOT: 'NOT',
  ASSIGN: 'ASSIGN', WALRUS: 'WALRUS', PLUS_ASSIGN: 'PLUS_ASSIGN',
  MINUS_ASSIGN: 'MINUS_ASSIGN', STAR_ASSIGN: 'STAR_ASSIGN', SLASH_ASSIGN: 'SLASH_ASSIGN',
  QUESTION: 'QUESTION', COLON: 'COLON',
  ARROW: 'ARROW',
  DOT: 'DOT',

  // Delimiters
  LPAREN: 'LPAREN', RPAREN: 'RPAREN',
  LBRACKET: 'LBRACKET', RBRACKET: 'RBRACKET',
  COMMA: 'COMMA',
  NEWLINE: 'NEWLINE',
  INDENT: 'INDENT',
  DEDENT: 'DEDENT',

  // Special
  EOF: 'EOF',
  COMMENT: 'COMMENT'
};

const KEYWORDS = new Set([
  'if', 'else', 'for', 'while', 'switch', 'case', 'default',
  'var', 'varip', 'import', 'export', 'series', 'simple',
  'break', 'continue', 'return',
  'true', 'false', 'na',
  'and', 'or', 'not',
  'to', 'by', 'in',
  'strategy', 'indicator', 'library',
  'type', 'method', 'enum'
]);

const TYPES = new Set([
  'int', 'float', 'bool', 'string', 'color', 'label', 'line', 'box',
  'table', 'array', 'matrix', 'map'
]);

export class Token {
  constructor(type, value, line, col) {
    this.type = type;
    this.value = value;
    this.line = line;
    this.col = col;
  }
  toString() {
    return `Token(${this.type}, ${JSON.stringify(this.value)}, L${this.line}:${this.col})`;
  }
}

export class Lexer {
  constructor(source) {
    this.source = source;
    this.pos = 0;
    this.line = 1;
    this.col = 1;
    this.tokens = [];
    this.indentStack = [0];
    this.parenDepth = 0;  // track open parens/brackets to suppress INDENT inside multi-line calls
    this.lastTokenType = null;  // last meaningful token type for continuation detection
  }

  peek() {
    return this.pos < this.source.length ? this.source[this.pos] : null;
  }

  advance() {
    const ch = this.source[this.pos++];
    if (ch === '\n') {
      this.line++;
      this.col = 1;
    } else {
      this.col++;
    }
    return ch;
  }

  lookahead(offset = 1) {
    const idx = this.pos + offset;
    return idx < this.source.length ? this.source[idx] : null;
  }

  tokenize() {
    // Pre-process: strip block comments, handle line continuations
    this.source = this.source.replace(/\/\*[\s\S]*?\*\//g, '');
    this.source = this.source.replace(/\\\n/g, ' ');

    while (this.pos < this.source.length) {
      this.tokenizeLine();
    }

    // Close any remaining indents
    while (this.indentStack.length > 1) {
      this.indentStack.pop();
      this.tokens.push(new Token(TokenType.DEDENT, '', this.line, this.col));
    }

    this.tokens.push(new Token(TokenType.EOF, '', this.line, this.col));
    return this.tokens;
  }

  tokenizeLine() {
    // Count leading whitespace at beginning of a line
    const lineStart = this.pos;
    let indent = 0;

    // Check if we're at the start of a line
    const atLineStart = this.col === 1;

    if (atLineStart) {
      while (this.peek() === ' ' || this.peek() === '\t') {
        if (this.peek() === '\t') indent += 4;
        else indent += 1;
        this.advance();
      }

      // Skip blank lines
      if (this.peek() === '\n' || this.peek() === null || this.peek() === '/' && this.lookahead() === '/') {
        if (this.peek() === '\n') this.advance();
        else if (this.peek() === '/' && this.lookahead() === '/') {
          this.skipLineComment();
          if (this.peek() === '\n') this.advance();
        }
        return;
      }

      // Emit indent/dedent tokens.
      // Suppress when:
      //   - inside parentheses/brackets (multi-line function call arguments)
      //   - previous line ended with a continuation token (ternary ? or :, binary operators)
      const CONTINUATION_TYPES = new Set([
        TokenType.QUESTION, TokenType.COLON,
        TokenType.PLUS, TokenType.MINUS, TokenType.STAR, TokenType.SLASH, TokenType.PERCENT,
        TokenType.EQ, TokenType.NEQ, TokenType.LT, TokenType.GT, TokenType.LTE, TokenType.GTE,
        TokenType.PLUS_ASSIGN, TokenType.MINUS_ASSIGN, TokenType.STAR_ASSIGN, TokenType.SLASH_ASSIGN,
        TokenType.ASSIGN, TokenType.WALRUS, TokenType.COMMA,
        TokenType.AND, TokenType.OR,
      ]);
      const isContinuation = this.parenDepth > 0 ||
        (this.lastTokenType !== null && CONTINUATION_TYPES.has(this.lastTokenType));
      const prevIndent = this.indentStack[this.indentStack.length - 1];
      if (!isContinuation) {
        if (indent > prevIndent) {
          this.indentStack.push(indent);
          this.tokens.push(new Token(TokenType.INDENT, indent, this.line, 1));
        } else if (indent < prevIndent) {
          while (this.indentStack.length > 1 && this.indentStack[this.indentStack.length - 1] > indent) {
            this.indentStack.pop();
            this.tokens.push(new Token(TokenType.DEDENT, indent, this.line, 1));
          }
        }
      }
    }

    // Tokenize the rest of the line
    while (this.pos < this.source.length && this.peek() !== '\n') {
      this.skipWhitespace();
      if (this.peek() === '\n' || this.peek() === null) break;

      const ch = this.peek();

      if (ch === '/' && this.lookahead() === '/') {
        this.skipLineComment();
        continue;
      }

      if (ch === '"' || ch === "'") {
        this.readString();
      } else if (ch === '#') {
        this.readColor();
      } else if (this.isDigit(ch) || (ch === '.' && this.isDigit(this.lookahead()))) {
        this.readNumber();
      } else if (this.isAlpha(ch) || ch === '_') {
        this.readIdentifier();
      } else {
        this.readOperator();
      }
    }

    if (this.peek() === '\n') {
      // Capture last meaningful token type before newline (for continuation detection on next line)
      let lastType = null;
      for (let i = this.tokens.length - 1; i >= 0; i--) {
        const t = this.tokens[i];
        if (t.type !== TokenType.NEWLINE && t.type !== TokenType.INDENT && t.type !== TokenType.DEDENT && t.type !== TokenType.COMMENT) {
          lastType = t.type;
          break;
        }
      }
      this.lastTokenType = lastType;

      // If inside parens OR last token is a continuation operator, suppress the NEWLINE
      // so multi-line expressions (ternary chains, split binary exprs) parse as one statement.
      const CONTINUATION_LINE_END = new Set([
        TokenType.QUESTION, TokenType.COLON,
        TokenType.PLUS, TokenType.MINUS, TokenType.STAR, TokenType.SLASH, TokenType.PERCENT,
        TokenType.EQ, TokenType.NEQ, TokenType.LT, TokenType.GT, TokenType.LTE, TokenType.GTE,
        TokenType.ASSIGN, TokenType.WALRUS, TokenType.COMMA,
        TokenType.AND, TokenType.OR,
      ]);
      const suppressNewline = this.parenDepth > 0 ||
        (lastType !== null && CONTINUATION_LINE_END.has(lastType));

      if (!suppressNewline) {
        this.tokens.push(new Token(TokenType.NEWLINE, '\\n', this.line, this.col));
      }
      this.advance();
    }
  }

  skipWhitespace() {
    while (this.pos < this.source.length && (this.peek() === ' ' || this.peek() === '\t') && this.peek() !== '\n') {
      this.advance();
    }
  }

  skipLineComment() {
    while (this.pos < this.source.length && this.peek() !== '\n') {
      this.advance();
    }
  }

  readString() {
    const quote = this.advance();
    const startLine = this.line;
    const startCol = this.col - 1;
    let str = '';
    while (this.pos < this.source.length && this.peek() !== quote) {
      if (this.peek() === '\\') {
        this.advance();
        const esc = this.advance();
        switch (esc) {
          case 'n': str += '\n'; break;
          case 't': str += '\t'; break;
          case '\\': str += '\\'; break;
          case '"': str += '"'; break;
          case "'": str += "'"; break;
          default: str += esc;
        }
      } else {
        str += this.advance();
      }
    }
    if (this.peek() === quote) this.advance();
    this.tokens.push(new Token(TokenType.STRING, str, startLine, startCol));
  }

  readColor() {
    const startLine = this.line;
    const startCol = this.col;
    let color = this.advance(); // #
    while (this.pos < this.source.length && /[0-9a-fA-F]/.test(this.peek())) {
      color += this.advance();
    }
    this.tokens.push(new Token(TokenType.COLOR, color, startLine, startCol));
  }

  readNumber() {
    const startLine = this.line;
    const startCol = this.col;
    let num = '';
    let isFloat = false;
    while (this.pos < this.source.length && (this.isDigit(this.peek()) || this.peek() === '.')) {
      if (this.peek() === '.') {
        if (isFloat) break;
        isFloat = true;
      }
      num += this.advance();
    }
    // Scientific notation
    if (this.peek() === 'e' || this.peek() === 'E') {
      num += this.advance();
      if (this.peek() === '+' || this.peek() === '-') num += this.advance();
      while (this.pos < this.source.length && this.isDigit(this.peek())) num += this.advance();
    }
    this.tokens.push(new Token(TokenType.NUMBER, parseFloat(num), startLine, startCol));
  }

  readIdentifier() {
    const startLine = this.line;
    const startCol = this.col;
    let id = '';
    while (this.pos < this.source.length && (this.isAlpha(this.peek()) || this.isDigit(this.peek()) || this.peek() === '_')) {
      id += this.advance();
    }

    // Handle dot-qualified identifiers for namespaces
    if (this.peek() === '.' && this.isAlpha(this.lookahead())) {
      // Check known namespaces
      const namespaces = ['ta', 'math', 'strategy', 'input', 'str', 'array', 'color', 'line', 'label',
                          'box', 'table', 'log', 'matrix', 'map', 'chart', 'runtime', 'syminfo',
                          'timeframe', 'ticker'];
      if (namespaces.includes(id)) {
        id += this.advance(); // .
        while (this.pos < this.source.length && (this.isAlpha(this.peek()) || this.isDigit(this.peek()) || this.peek() === '_')) {
          id += this.advance();
        }
      }
    }

    if (id === 'true' || id === 'false') {
      this.tokens.push(new Token(TokenType.BOOL, id === 'true', startLine, startCol));
    } else if (id === 'na') {
      this.tokens.push(new Token(TokenType.NA, null, startLine, startCol));
    } else if (id === 'and') {
      this.tokens.push(new Token(TokenType.AND, 'and', startLine, startCol));
    } else if (id === 'or') {
      this.tokens.push(new Token(TokenType.OR, 'or', startLine, startCol));
    } else if (id === 'not') {
      this.tokens.push(new Token(TokenType.NOT, 'not', startLine, startCol));
    } else if (TYPES.has(id)) {
      this.tokens.push(new Token(TokenType.TYPE, id, startLine, startCol));
    } else if (KEYWORDS.has(id)) {
      this.tokens.push(new Token(TokenType.KEYWORD, id, startLine, startCol));
    } else {
      this.tokens.push(new Token(TokenType.IDENTIFIER, id, startLine, startCol));
    }
  }

  readOperator() {
    const startLine = this.line;
    const startCol = this.col;
    const ch = this.advance();

    switch (ch) {
      case '+':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.PLUS_ASSIGN, '+=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.PLUS, '+', startLine, startCol));
        break;
      case '-':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.MINUS_ASSIGN, '-=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.MINUS, '-', startLine, startCol));
        break;
      case '*':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.STAR_ASSIGN, '*=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.STAR, '*', startLine, startCol));
        break;
      case '/':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.SLASH_ASSIGN, '/=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.SLASH, '/', startLine, startCol));
        break;
      case '%':
        this.tokens.push(new Token(TokenType.PERCENT, '%', startLine, startCol));
        break;
      case '=':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.EQ, '==', startLine, startCol)); }
        else if (this.peek() === '>') { this.advance(); this.tokens.push(new Token(TokenType.ARROW, '=>', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.ASSIGN, '=', startLine, startCol));
        break;
      case '!':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.NEQ, '!=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.NOT, '!', startLine, startCol));
        break;
      case '<':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.LTE, '<=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.LT, '<', startLine, startCol));
        break;
      case '>':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.GTE, '>=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.GT, '>', startLine, startCol));
        break;
      case ':':
        if (this.peek() === '=') { this.advance(); this.tokens.push(new Token(TokenType.WALRUS, ':=', startLine, startCol)); }
        else this.tokens.push(new Token(TokenType.COLON, ':', startLine, startCol));
        break;
      case '?':
        this.tokens.push(new Token(TokenType.QUESTION, '?', startLine, startCol));
        break;
      case '(':
        this.parenDepth++;
        this.tokens.push(new Token(TokenType.LPAREN, '(', startLine, startCol));
        break;
      case ')':
        if (this.parenDepth > 0) this.parenDepth--;
        this.tokens.push(new Token(TokenType.RPAREN, ')', startLine, startCol));
        break;
      case '[':
        this.parenDepth++;
        this.tokens.push(new Token(TokenType.LBRACKET, '[', startLine, startCol));
        break;
      case ']':
        if (this.parenDepth > 0) this.parenDepth--;
        this.tokens.push(new Token(TokenType.RBRACKET, ']', startLine, startCol));
        break;
      case ',':
        this.tokens.push(new Token(TokenType.COMMA, ',', startLine, startCol));
        break;
      case '.':
        this.tokens.push(new Token(TokenType.DOT, '.', startLine, startCol));
        break;
      default:
        // Unknown character, skip
        break;
    }
  }

  isDigit(ch) { return ch && ch >= '0' && ch <= '9'; }
  isAlpha(ch) { return ch && ((ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || ch === '_'); }
}
