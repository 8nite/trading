type AnyRecord = Record<string, unknown>;

export interface ReadableCollection<T extends object> {
  findOne(filter: Partial<T>): T | null;
  where(predicate: (item: T) => boolean): T[];
  chain(): ResultChain<T>;
  data(): T[];
}

export class MemoryCollection<T extends object> implements ReadableCollection<T> {
  constructor(private readonly documents: T[]) {}

  findOne(filter: Partial<T>): T | null {
    return this.documents.find((doc) => matchesFilter(doc, filter)) ?? null;
  }

  where(predicate: (item: T) => boolean): T[] {
    return this.documents.filter(predicate);
  }

  chain(): ResultChain<T> {
    return new ResultChain<T>(this.documents);
  }

  data(): T[] {
    return [...this.documents];
  }
}

export class ResultChain<T extends object> {
  private result: T[];

  constructor(source: T[]) {
    this.result = [...source];
  }

  find(filter: Partial<T>): this {
    if (filter && Object.keys(filter).length > 0) {
      this.result = this.result.filter((doc) => matchesFilter(doc, filter));
    }
    return this;
  }

  simplesort(field: keyof T & string, descending = false): this {
    this.result = [...this.result].sort((a, b) => compareValues((a as AnyRecord)[field], (b as AnyRecord)[field], descending));
    return this;
  }

  limit(count: number): this {
    if (Number.isFinite(count) && count >= 0) {
      this.result = this.result.slice(0, count);
    }
    return this;
  }

  data(): T[] {
    return [...this.result];
  }
}

const matchesFilter = <T extends object>(doc: T, filter: Partial<T>): boolean => {
  const record = doc as AnyRecord;
  return Object.entries(filter).every(([key, value]) => record[key] === value);
};

const compareValues = (a: unknown, b: unknown, descending: boolean): number => {
  if (a === b) {
    return 0;
  }
  if (a === undefined || a === null) {
    return 1;
  }
  if (b === undefined || b === null) {
    return -1;
  }
  if (a > b) {
    return descending ? -1 : 1;
  }
  if (a < b) {
    return descending ? 1 : -1;
  }
  return 0;
};
