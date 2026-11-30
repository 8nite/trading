import AccountMonitor from "./accountMonitor";

// Ensure this runs only once on the server side
let isInitialized = false;

if (!isInitialized && typeof window === "undefined") {
  console.log("Initializing monitoring service (server-side)...");
  AccountMonitor.getInstance().startMonitoring();
  isInitialized = true;
}

export default function init() {
  // This function is empty but can be used to add more initialization logic if needed
}
