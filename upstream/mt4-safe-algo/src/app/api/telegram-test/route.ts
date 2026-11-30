import { NextResponse } from "next/server";
import { headers } from "next/headers";

async function validateApiKey() {
  const headersList = await headers();
  const apiKey = headersList.get("x-api-key") ?? "";

  if (!apiKey) {
    console.error("No API key provided");
    return false;
  }

  if (!process.env.API_SECRET) {
    console.error("API_SECRET not configured in environment variables");
    return false;
  }

  const isValid = apiKey === process.env.API_SECRET;
  if (!isValid) {
    console.error("Invalid API key provided");
  }
  return isValid;
}

export async function GET() {
  try {
    // Validate API key
    if (!(await validateApiKey())) {
      return NextResponse.json(
        {
          success: false,
          code: 401,
          error: "Unauthorized",
        },
        { status: 401 }
      );
    }

    const botToken = process.env.TELEGRAM_BOT_TOKEN;
    const chatId = process.env.TELEGRAM_CHAT_ID;

    console.log("Testing Telegram with:", {
      botTokenExists: !!botToken,
      botTokenLength: botToken?.length,
      chatIdExists: !!chatId,
      chatIdValue: chatId,
    });

    if (!botToken || !chatId) {
      return NextResponse.json({
        success: false,
        error: "Telegram configuration missing",
        botToken: !!botToken,
        chatId: !!chatId,
      });
    }

    // Test the bot token first
    console.log("Validating bot token...");
    const validateResponse = await fetch(
      `https://api.telegram.org/bot${botToken}/getMe`
    );
    const validateData = await validateResponse.json();
    console.log("Bot validation response:", validateData);

    if (!validateResponse.ok) {
      return NextResponse.json({
        success: false,
        error: "Invalid bot token",
        details: validateData,
      });
    }

    // Send a test message
    console.log("Sending test message...");
    const messageResponse = await fetch(
      `https://api.telegram.org/bot${botToken}/sendMessage`,
      {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          chat_id: chatId,
          text: "🔧 Test message from MT4 Safe Algo\nIf you see this, the Telegram configuration is working correctly!",
          parse_mode: "HTML",
        }),
      }
    );

    const messageData = await messageResponse.json();
    console.log("Message send response:", messageData);

    return NextResponse.json({
      success: true,
      messageStatus: messageData,
      debug: {
        botTokenExists: !!botToken,
        botTokenLength: botToken?.length,
        chatIdExists: !!chatId,
        chatIdValue: chatId,
      },
    });
  } catch (error) {
    console.error("Error testing Telegram:", error);
    return NextResponse.json({
      success: false,
      error: "Failed to test Telegram configuration",
      details: error instanceof Error ? error.message : String(error),
    });
  }
}
