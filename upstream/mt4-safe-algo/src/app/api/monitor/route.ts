import { NextResponse } from "next/server";
import AccountMonitor from "@/lib/accountMonitor";
import { headers } from "next/headers";

// Start monitoring immediately when this module is loaded
console.log("Starting account monitoring service on module load...");
AccountMonitor.getInstance().startMonitoring();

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

// Endpoint now ensures monitoring is running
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

    // Ensure monitoring is running
    const monitor = AccountMonitor.getInstance();
    monitor.startMonitoring(); // This is safe to call multiple times

    return NextResponse.json({
      success: true,
      status: "Monitoring service is running",
      lastCheck: new Date().toISOString(),
    });
  } catch (error) {
    console.error("Error checking monitoring service:", error);
    return NextResponse.json({
      success: false,
      error: "Failed to check monitoring service",
      details: error instanceof Error ? error.message : String(error),
    });
  }
}
