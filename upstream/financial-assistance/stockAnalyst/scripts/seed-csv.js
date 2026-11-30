import fs from 'fs';
import path from 'path';

const symbols = ['AAPL', 'MSFT', 'GOOG', 'AMZN', 'TSLA'];
const dir = path.resolve('data/statement-csv');
if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });

const key = `Gross Margin,60,58,55\nEarnings Per Share USD,5.12,4.8,4.5\nReturn on Equity %,45,42,40\nOperating Margin %,30,28,27\nNet Income USD Mil,60000,55000,52000\nRevenue USD Mil,120000,115000,110000`;
const balance = `Total current assets,50000,48000,46000\nTotal non-current assets,150000,148000,145000\nTotal current liabilities,30000,29000,28000\nTotal non-current liabilities,40000,38000,36000\nTotal assets,200000,196000,191000\nTotal stockholders' equity,130000,129000,127000`;
const cash = `Net cash provided by operating activities,90000,85000,82000\nNet cash used for investing activities,-20000,-18000,-17000\nNet cash provided by (used for) financing activities,-15000,-14000,-13000`;
const income = `Total operating expenses,70000,68000,65000`;

for (const sym of symbols) {
  fs.writeFileSync(path.join(dir, `${sym}-Key.csv`), key, 'utf-8');
  fs.writeFileSync(path.join(dir, `${sym}-Balance.csv`), balance, 'utf-8');
  fs.writeFileSync(path.join(dir, `${sym}-Cash.csv`), cash, 'utf-8');
  fs.writeFileSync(path.join(dir, `${sym}-Income.csv`), income, 'utf-8');
}
