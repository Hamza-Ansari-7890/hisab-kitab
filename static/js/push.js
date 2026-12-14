(() => {
  const controls = document.getElementById("devicePushControls");
  const button = document.getElementById("devicePushToggle");
  const status = document.getElementById("devicePushStatus");
  if (!controls || !button || !status) return;

  const publicKey = controls.dataset.vapidPublicKey || "";
  const csrfToken = document.querySelector('meta[name="csrf-token"]')?.content || "";
  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isStandalone = navigator.standalone === true ||
    (typeof window.matchMedia === "function" &&
      window.matchMedia("(display-mode: standalone)").matches);
  const requiresHomeScreen = isIOS && !isStandalone;
  let registration = null;
  let subscription = null;

  function setStatus(message) {
    status.textContent = message;
  }

  function setActive(active) {
    button.dataset.active = active ? "true" : "false";
    button.setAttribute("aria-pressed", active ? "true" : "false");
    button.textContent = active
      ? "Disable Device Notifications"
      : "Enable Device Notifications";
  }

  function setBusy(busy) {
    button.disabled = busy;
    button.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function decodeVapidKey(value) {
    const padding = "=".repeat((4 - (value.length % 4)) % 4);
    const decoded = atob((value + padding).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(decoded, (character) => character.charCodeAt(0));
  }

  async function postSubscription(path, body) {
    const response = await fetch(path, {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.headers.get("content-type")?.includes("application/json")) {
      throw new Error("Your session may have expired. Sign in and try again.");
    }
    if (!response.ok) {
      throw new Error(result.error || "Could not update device notifications.");
    }
    return result;
  }

  async function saveSubscription(value) {
    const json = value.toJSON();
    await postSubscription("/api/push/subscribe", json);
    subscription = value;
    setActive(true);
    setStatus("This device is ready for Hisab Kitab push alerts.");
  }

  async function enableNotifications() {
    if (Notification.permission !== "granted") {
      const permission = await Notification.requestPermission();
      if (permission !== "granted") {
        setStatus("Notifications are blocked. Allow them in your browser or device settings.");
        return;
      }
    }
    if (!registration) {
      registration = await navigator.serviceWorker.ready;
    }
    subscription = await registration.pushManager.getSubscription();
    if (!subscription) {
      subscription = await registration.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey: decodeVapidKey(publicKey),
      });
    }
    await saveSubscription(subscription);
  }

  async function disableNotifications() {
    if (!subscription && registration) {
      subscription = await registration.pushManager.getSubscription();
    }
    if (!subscription) {
      setActive(false);
      setStatus("Device notifications are off.");
      return;
    }
    await postSubscription("/api/push/unsubscribe", {
      endpoint: subscription.endpoint,
    });
    await subscription.unsubscribe();
    subscription = null;
    setActive(false);
    setStatus("Device notifications are off on this device.");
  }

  button.addEventListener("click", async () => {
    setBusy(true);
    try {
      if (button.dataset.active === "true") {
        await disableNotifications();
      } else {
        await enableNotifications();
      }
    } catch (error) {
      setStatus(error.message || "Device notifications could not be updated.");
    } finally {
      setBusy(false);
    }
  });

  async function initialize() {
    setActive(false);
    if (requiresHomeScreen) {
      button.disabled = true;
      setStatus(
        "On iPhone or iPad, open this page in Safari, use Share → Add to Home Screen, then enable push from the installed app."
      );
      return;
    }
    if (!("serviceWorker" in navigator) || !("PushManager" in window) ||
        !("Notification" in window)) {
      button.disabled = true;
      setStatus("This browser does not support device push notifications.");
      return;
    }
    if (!publicKey) {
      button.disabled = true;
      setStatus("Device notifications are not configured on this server yet.");
      return;
    }
    try {
      registration = await navigator.serviceWorker.register("/sw.js");
      subscription = await registration.pushManager.getSubscription();
      if (Notification.permission === "denied") {
        button.disabled = true;
        setStatus("Notifications are blocked. Allow them in browser or device settings.");
        return;
      }
      if (subscription) {
        await saveSubscription(subscription);
      } else if (Notification.permission === "granted") {
        await enableNotifications();
      } else {
        setStatus("Enable alerts on this device for group, repayment, and budget updates.");
      }
    } catch (error) {
      button.disabled = false;
      setStatus(error.message || "Could not connect this device to push notifications.");
    }
  }

  initialize();
})();
