import { createClient } from "@supabase/supabase-js";
import "./style.css";

const app = {
  url: import.meta.env.VITE_SUPABASE_URL,
  key: import.meta.env.VITE_SUPABASE_ANON_KEY,
};
const setupWarning = document.querySelector("#setup-warning");
const notice = document.querySelector("#notice");
const signInCard = document.querySelector("#sign-in-card");
const dashboard = document.querySelector("#dashboard");
const signOutButton = document.querySelector("#sign-out");
const deviceList = document.querySelector("#device-list");
const connectorStatus = document.querySelector("#connector-status");
const accountSummary = document.querySelector("#account-summary");
const activityList = document.querySelector("#activity");

let supabase;
let refreshTimer;
let selectedDeviceId = localStorage.getItem("trade-bot-device");
let selectedConnectorOnline = false;
let selectedTargetSummary = "";

function showNotice(message, isError = false) {
  notice.textContent = message;
  notice.classList.toggle("error", isError);
  notice.classList.toggle("hidden", !message);
}

function setSignedIn(signedIn) {
  signInCard.classList.toggle("hidden", signedIn);
  dashboard.classList.toggle("hidden", !signedIn);
  signOutButton.classList.toggle("hidden", !signedIn);
  if (signedIn) {
    refreshDashboard();
    clearInterval(refreshTimer);
    refreshTimer = setInterval(refreshDashboard, 5000);
  } else {
    clearInterval(refreshTimer);
  }
}

async function loadDevices() {
  selectedConnectorOnline = false;
  const { data, error } = await supabase
    .from("trading_devices")
    .select("id,name,last_seen_at,account_snapshot")
    .order("last_seen_at", { ascending: false, nullsFirst: false });
  if (error) throw error;

  deviceList.replaceChildren();
  selectedTargetSummary = "";
  if (!data?.length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "No paired Windows connector";
    deviceList.append(option);
    connectorStatus.textContent =
      "On the Windows MT5 computer, authenticate and run the Trade Bot connector.";
    accountSummary.textContent = "";
    return;
  }

  for (const device of data) {
    const option = document.createElement("option");
    option.value = device.id;
    option.textContent = device.name;
    deviceList.append(option);
  }
  const selectionExists = data.some((device) => device.id === selectedDeviceId);
  if (!selectionExists) selectedDeviceId = data[0].id;
  deviceList.value = selectedDeviceId;
  localStorage.setItem("trade-bot-device", selectedDeviceId);
  const device = data.find((item) => item.id === selectedDeviceId);
  const lastSeen = device.last_seen_at
    ? new Date(device.last_seen_at).toLocaleString()
    : "never";
  const online =
    device.last_seen_at && Date.now() - new Date(device.last_seen_at).getTime() < 60000;
  selectedConnectorOnline = Boolean(online);
  connectorStatus.textContent = `${online ? "Online" : "Offline"} · last seen ${lastSeen}`;
  const snapshot = device.account_snapshot ?? {};
  selectedTargetSummary = snapshot.login
    ? `${snapshot.trade_mode === 2 ? "REAL" : "DEMO/CONTEST"} account ${snapshot.login} on ${snapshot.server}`
    : `connector ${device.name}`;
  accountSummary.textContent = snapshot.login
    ? `MT5 ${snapshot.trade_mode === 2 ? "REAL" : "DEMO/CONTEST"} · account ${snapshot.login} · ${snapshot.server} · balance ${Number(snapshot.balance).toFixed(2)} · equity ${Number(snapshot.equity).toFixed(2)} · automatic strategy ${snapshot.auto_trading ? "ON" : "OFF"}`
    : "No MT5 account status received yet.";
}

async function loadCommands() {
  const { data, error } = await supabase
    .from("trading_commands")
    .select("action,status,result,created_at")
    .order("created_at", { ascending: false })
    .limit(10);
  if (error) throw error;
  activityList.replaceChildren();
  for (const command of data ?? []) {
    const item = document.createElement("li");
    const when = new Date(command.created_at).toLocaleString();
    item.textContent = `${when} — ${command.action}: ${command.status}${command.result ? ` — ${command.result}` : ""}`;
    if (command.status === "failed") item.className = "failed";
    activityList.append(item);
  }
}

async function refreshDashboard() {
  try {
    await Promise.all([loadDevices(), loadCommands()]);
  } catch (error) {
    showNotice(error.message, true);
  }
}

async function enqueue(action, confirmation) {
  if (!selectedDeviceId || !selectedConnectorOnline) {
    showNotice("Select an online connector first.", true);
    return;
  }
  if (
    confirmation &&
    !window.confirm(`${confirmation}\n\nTarget: ${selectedTargetSummary}`)
  ) {
    return;
  }
  const { error } = await supabase.from("trading_commands").insert({
    device_id: selectedDeviceId,
    action,
    confirmed: true,
  });
  if (error) throw error;
  showNotice(`Command "${action}" queued for the selected connector.`);
  await loadCommands();
}

document.querySelector("#sign-in-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const email = new FormData(event.currentTarget).get("email").toString().trim();
  try {
    const redirectTo = new URL(import.meta.env.BASE_URL, window.location.origin).href;
    const { error } = await supabase.auth.signInWithOtp({
      email,
      options: { emailRedirectTo: redirectTo },
    });
    if (error) throw error;
    showNotice(`A sign-in link was sent to ${email}. Open it on this device to continue.`);
  } catch (error) {
    showNotice(error.message, true);
  }
});

document.querySelector("#sign-out").addEventListener("click", async () => {
  const { error } = await supabase.auth.signOut();
  if (error) showNotice(error.message, true);
});

document.querySelector("#refresh").addEventListener("click", refreshDashboard);
deviceList.addEventListener("change", () => {
  selectedDeviceId = deviceList.value;
  localStorage.setItem("trade-bot-device", selectedDeviceId);
  refreshDashboard();
});

document.querySelector("#scan-once").addEventListener("click", () => {
  enqueue(
    "scan_once",
    "A scan may open a trade on the connected MT5 account. Send this command?",
  ).catch((error) => showNotice(error.message, true));
});
document.querySelector("#start-auto").addEventListener("click", () => {
  enqueue(
    "start_auto",
    "Start automatic trading? The Windows connector must have --allow-remote-auto enabled and will place trades on future signals until stopped.",
  ).catch((error) => showNotice(error.message, true));
});
document.querySelector("#stop-auto").addEventListener("click", () => {
  enqueue("stop_auto", "").catch((error) => showNotice(error.message, true));
});
document.querySelector("#close-positions").addEventListener("click", () => {
  enqueue(
    "close_positions",
    "Close all positions tagged by this bot on the selected account? This may realize losses.",
  ).catch((error) => showNotice(error.message, true));
});

if (!app.url || !app.key) {
  setupWarning.textContent =
    "Supabase is not configured for this deployment. Set VITE_SUPABASE_URL and VITE_SUPABASE_ANON_KEY in the web build environment.";
  setupWarning.classList.remove("hidden");
  signInCard.classList.add("hidden");
} else {
  supabase = createClient(app.url, app.key);
  supabase.auth.onAuthStateChange((_event, session) => {
    setSignedIn(Boolean(session));
  });
  supabase.auth.getSession().then(({ data, error }) => {
    if (error) showNotice(error.message, true);
    setSignedIn(Boolean(data?.session));
  });
}

if ("serviceWorker" in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register(`${import.meta.env.BASE_URL}sw.js`, {
    scope: import.meta.env.BASE_URL,
  });
}
