import fetch from "node-fetch";

async function testSignalGet() {
  const API_KEY = process.env.SIGNAL_API_KEY || "";
  const accountId = 11632704;
  const lots = 0.03;
  const BASE_URL = "https://mt4.nexvision.cc";

  try {
    console.log("Testing GET /api/signals");
    console.log("Account ID:", accountId);
    console.log("Lot Size:", lots);
    console.log("Using URL:", BASE_URL);

    // First get all signals for the account
    const allSignalsResponse = await fetch(
      `${BASE_URL}/api/signals?accountId=${accountId}`,
      {
        method: "GET",
        headers: {
          "Content-Type": "application/json",
          "x-api-key": API_KEY,
        },
      }
    );

    const allSignalsData = await allSignalsResponse.json();

    console.log("\n=== All Signals ===");
    console.log(
      "Total signals for account:",
      allSignalsData.signals?.length || 0
    );

    // Get signals filtered by lot size
    const filteredResponse = await fetch(
      `${BASE_URL}/api/signals?accountId=${accountId}&lots=${lots}`,
      {
        method: "GET",
        headers: {
          "Content-Type": "application/json",
          "x-api-key": API_KEY,
        },
      }
    );

    const filteredData = await filteredResponse.json();

    console.log("\n=== Filtered Signals (0.03 lots) ===");
    console.log("Total filtered signals:", filteredData.signals?.length || 0);

    if (allSignalsData.signals && allSignalsData.signals.length > 0) {
      console.log("\nDetailed Signal Analysis:");

      // Group signals by lot size
      const lotSizeGroups = {};
      allSignalsData.signals.forEach((signal) => {
        const lotSize = signal.lots;
        if (!lotSizeGroups[lotSize]) {
          lotSizeGroups[lotSize] = [];
        }
        lotSizeGroups[lotSize].push(signal);
      });

      console.log("\nSignals grouped by lot size:");
      Object.entries(lotSizeGroups).forEach(([lotSize, signals]) => {
        console.log(`\nLot size ${lotSize}: ${signals.length} signals`);
        signals.forEach((signal) => {
          console.log(
            `  - Ticket: ${signal.ticket}, Symbol: ${signal.symbol}, Type: ${signal.type}`
          );
        });
      });

      if (filteredData.signals && filteredData.signals.length > 0) {
        console.log("\n=== Active Signals (0.03 lots) - Detailed View ===");
        filteredData.signals.forEach((signal, index) => {
          console.log(`\nSignal ${index + 1}:`);
          console.log("- Ticket:", signal.ticket);
          console.log("- Symbol:", signal.symbol);
          console.log("- Type:", signal.type.toLowerCase());
          console.log("- Lots:", signal.lots);
          console.log("- AccountId:", signal.accountId);
          console.log(
            "- Last Updated:",
            signal.timestamp
              ? new Date(signal.timestamp).toLocaleString()
              : "N/A"
          );
        });

        // Check for any potential matching issues
        console.log("\n=== Potential Matching Issues Check ===");
        filteredData.signals.forEach((signal) => {
          // Check symbol format
          if (signal.symbol.includes("/")) {
            console.log(
              `Warning: Symbol contains forward slash: ${signal.symbol}`
            );
          }

          // Check lot size precision
          const lotPrecision =
            signal.lots.toString().split(".")[1]?.length || 0;
          if (lotPrecision > 2) {
            console.log(
              `Warning: High lot size precision for ticket ${signal.ticket}: ${signal.lots}`
            );
          }

          // Check type case
          if (signal.type !== signal.type.toLowerCase()) {
            console.log(
              `Warning: Trade type case mismatch for ticket ${signal.ticket}: ${signal.type}`
            );
          }
        });

        // Show summary of symbols and types
        const symbols = new Set(filteredData.signals.map((s) => s.symbol));
        const types = new Set(filteredData.signals.map((s) => s.type));

        console.log("\n=== Signal Summary ===");
        console.log("Unique Symbols:", Array.from(symbols).join(", "));
        console.log("Trade Types:", Array.from(types).join(", "));
      }
    }
  } catch (error) {
    console.error("Test failed:", error);
  }
}

// Run the test
testSignalGet().catch(console.error);
