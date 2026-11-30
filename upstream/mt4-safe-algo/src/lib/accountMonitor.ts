import clientPromise from "@/lib/mongodb";

interface Account {
  accountId: number;
  accountName: string;
  balance: number;
  equity: number;
  lastUpdate: Date;
  enableAlerts: boolean;
  telegramChatId?: string;
}

class AccountMonitor {
  private static instance: AccountMonitor;
  private monitorInterval: NodeJS.Timeout | null = null;
  private lastAlertSent: Map<number, Date> = new Map(); // Track last alert time per account
  private readonly ALERT_INTERVAL = 60 * 60 * 1000; // 60 minutes in milliseconds
  private readonly MINIMUM_REPEAT_ALERT = 30 * 60 * 1000; // 30 minutes between repeated alerts
  private startTime: Date | null = null;

  private constructor() {}

  public static getInstance(): AccountMonitor {
    if (!AccountMonitor.instance) {
      AccountMonitor.instance = new AccountMonitor();
    }
    return AccountMonitor.instance;
  }

  private async sendTelegramAlert(message: string, chatId?: string) {
    const botToken = process.env.TELEGRAM_BOT_TOKEN;
    const defaultChatId = process.env.TELEGRAM_CHAT_ID;

    if (!botToken || (!defaultChatId && !chatId)) {
      console.error("Telegram configuration missing");
      return;
    }

    const targetChatId = chatId || defaultChatId;

    try {
      const response = await fetch(
        `https://api.telegram.org/bot${botToken}/sendMessage`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            chat_id: targetChatId,
            text: message,
            parse_mode: "HTML",
          }),
        }
      );

      if (!response.ok) {
        throw new Error(`Telegram API error: ${response.status}`);
      }
    } catch (error) {
      console.error("Failed to send Telegram alert:", error);
    }
  }

  private async checkAccounts() {
    try {
      const client = await clientPromise;
      const db = client.db(process.env.MONGODB_DB);
      const accountsCollection = db.collection("accounts");

      const now = new Date();

      // Skip checking for alerts on weekends (Saturday = 6, Sunday = 0)
      if (now.getDay() === 0 || now.getDay() === 6) {
        return;
      }

      const accounts = (await accountsCollection
        .find({
          enableAlerts: true,
        })
        .toArray()) as unknown as Account[];

      for (const account of accounts) {
        const lastUpdate = new Date(account.lastUpdate);
        const timeSinceUpdate = now.getTime() - lastUpdate.getTime();

        if (timeSinceUpdate > this.ALERT_INTERVAL) {
          // Check if we should send a repeat alert
          const lastAlert = this.lastAlertSent.get(account.accountId);
          if (
            !lastAlert ||
            now.getTime() - lastAlert.getTime() > this.MINIMUM_REPEAT_ALERT
          ) {
            const message =
              `⚠️ <b>Account Update Alert</b>\n\n` +
              `Account: ${account.accountName} (${account.accountId})\n` +
              `Last Update: ${lastUpdate.toLocaleString()}\n` +
              `Time Since Update: ${Math.floor(
                timeSinceUpdate / 60000
              )} minutes\n` +
              `Last Known Balance: ${account.balance}\n` +
              `Last Known Equity: ${account.equity}`;

            await this.sendTelegramAlert(message, account.telegramChatId);
            this.lastAlertSent.set(account.accountId, now);
          }
        }
      }
    } catch (error) {
      console.error("Error in account monitoring:", error);
    }
  }

  public startMonitoring() {
    if (this.monitorInterval) {
      console.log(
        "Monitoring already running since",
        this.startTime?.toISOString()
      );
      return;
    }

    console.log("Starting account monitoring service");
    this.startTime = new Date();
    this.monitorInterval = setInterval(() => this.checkAccounts(), 60000); // Check every minute
    this.checkAccounts(); // Run initial check
  }

  public stopMonitoring() {
    if (this.monitorInterval) {
      clearInterval(this.monitorInterval);
      this.monitorInterval = null;
      this.startTime = null;
      console.log("Account monitoring stopped");
    }
  }

  public isRunning(): boolean {
    return this.monitorInterval !== null;
  }

  public getStartTime(): Date | null {
    return this.startTime;
  }
}

export default AccountMonitor;
