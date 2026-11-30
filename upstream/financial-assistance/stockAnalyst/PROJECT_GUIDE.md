# Stock Analyst Project Guide

## 1. Project Description
**Stock Analyst** is a sophisticated, automated stock analysis pipeline and dashboard built with **Node.js** (for backend jobs) and **Next.js** (for the web dashboard).

The primary goal of the project is to aggregate financial data—prices, fundamentals, and financial statements—for over 8,800 US stocks, analyze them using a custom scoring algorithm (investment grade), and present top opportunities in a real-time web interface.

### Key Capabilities
-   **Automated Data Pipeline**: A background scheduler (via `node-cron`) automatically fetches data from multiple external providers.
-   **Financial Analysis Engine**: Calculates complex metrics like DuPont analysis, cash flow trends, and growth scores to identify "turnaround" or "value" candidates.
-   **Web Dashboard**: A modern UI to search, sort, and filter promising stocks based on their calculated scores.

## 2. Architecture
The project follows a split architecture:
1.  **Job Scheduler (Node.js)**: Orchestrates data fetching.
    -   `cli.ts`: The main entry point for running jobs.
    -   `jobs/`: Contains logic for `symbols`, `prices`, `fundamentals`, `statements`, and `reports`.
    -   `datasources/`: Connects to external APIs (Polygon, Alpha Vantage, SEC EDGAR, etc.).
2.  **Web Dashboard (Next.js)**: Reads the analyzed data from the SQLite database and displays it to the user.
    -   Located in `/web`.
    -   Uses API routes to expose data to the frontend.
3.  **Storage**: Uses **SQLite** (`data/stock-analyst.sqlite`) as a shared data store between the jobs and the dashboard.

## 3. How to Do This (Usage Guide)

### Prerequisites
-   Node.js 18+
-   Active API keys in `.env` (Polygon, Tiingo, etc.)

### Running the Project (Recommended)
You currently have `npm run start` running, which starts both the web server and the scheduler.

```bash
# Start everything (Web Dashboard + Background Jobs)
npm run start
```
-   **Dashboard**: Open http://localhost:3000
-   **Logs**: Check `logs/` directory for detailed execution logs.

### Manual Data Updates
If you want to manually trigger specific parts of the pipeline:

1.  **Build the project** (required after code changes):
    ```bash
    npm run build
    ```

2.  **Run specific jobs**:
    ```bash
    # Update stock list (from SEC)
    node dist/cli.js symbols

    # Update Prices (using Polygon)
    node dist/cli.js prices

    # Update Fundamentals (using Multi-provider)
    node dist/cli.js fundamentals

    # Update Financial Statements (from SEC EDGAR)
    node dist/cli.js statements

    # Run Analysis & Scoring (after data is updated)
    node dist/cli.js reports
    ```

### Configuring the Pipeline
The project behavior is controlled by the `.env` file. You can change data providers or concurrency usage there.
-   **Switch Price Provider**: set `PRICE_SOURCE=yahoo` (Free/Unlimited) or `tiingo` / `polygon`.
-   **Adjust Speed**: Change `PRICE_CONCURRENCY` (higher = faster, but watch rate limits).

## 4. Major Data Sources (Used in your setup)

Based on your current `.env` configuration, here are the active data sources:

| Data Type | Active Source | Provider Details |
| :--- | :--- | :--- |
| **Symbols** | **SEC** | Uses the official SEC list to discover all active US tickers (~8,800 symbols). |
| **Prices** | **Polygon.io** | **Primary Price Source**. You are using Polygon (`PRICE_SOURCE=polygon`) which offers high-quality, reliable historical price data. |
| **Fundamentals** | **Multi-Source** | **Smart Combo**. Your system uses a prioritized list: **Yahoo Finance** (1st), **Alpha Vantage** (2nd), and **Tiingo** (3rd). This strategy maximizes coverage while minimizing API costs. |
| **Statements** | **SEC EDGAR** | **Official Filings**. The system pulls Income Statements, Balance Sheets, and Cash Flows directly from the SEC's API (`STATEMENTS_SOURCE=edgar`). This ensures 100% accuracy and "source of truth" data without relying on 3rd party aggregators. |

### Legacy/Backup Sources
The codebase also supports:
-   **Stooq**: An alternative free price source (often blocks requests).
-   **FMP (Financial Modeling Prep)**: Supported but largely deprecated in favor of free SEC data.
-   **Finnhub**: Another backup for fundamentals.
