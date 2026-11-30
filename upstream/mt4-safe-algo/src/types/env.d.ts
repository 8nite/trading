declare global {
  namespace NodeJS {
    interface ProcessEnv {
      MONGODB_URI: string;
      MONGODB_DB: string;
      MONGODB_COLLECTION: string;
      API_SECRET: string;
      TELEGRAM_BOT_TOKEN: string;
      TELEGRAM_CHAT_ID: string;
      [key: string]: string | undefined;
    }
  }
}
