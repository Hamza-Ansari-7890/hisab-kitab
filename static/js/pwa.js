(() => {
  const banner = document.getElementById("pwaInstallBanner");
  const message = document.getElementById("pwaInstallMessage");
  const installButton = document.getElementById("pwaInstallButton");
  const dismissButton = document.getElementById("pwaInstallDismiss");

  if (!banner || !message || !installButton || !dismissButton) return;

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch((error) => {
      console.error("Service worker registration failed:", error);
    });
  }

  const dismissedKey = "hisabKitabInstallHelpDismissed";
  let dismissed = false;
  try {
    dismissed = window.localStorage.getItem(dismissedKey) === "true";
  } catch (error) {
    console.warn("Could not read PWA install preference:", error);
  }

  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isStandalone = navigator.standalone === true ||
    (typeof window.matchMedia === "function" &&
      window.matchMedia("(display-mode: standalone)").matches);

  let deferredInstallPrompt = null;
  const showBanner = () => {
    if (!dismissed && !isStandalone) banner.hidden = false;
  };

  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferredInstallPrompt = event;
    message.textContent = "Add Hisab Kitab to your device for quick access.";
    installButton.hidden = false;
    showBanner();
  });

  installButton.addEventListener("click", async () => {
    if (!deferredInstallPrompt) return;
    deferredInstallPrompt.prompt();
    await deferredInstallPrompt.userChoice;
    deferredInstallPrompt = null;
    banner.hidden = true;
  });

  if (isIOS && !isStandalone && !dismissed) {
    const userAgent = navigator.userAgent;
    const isSafari = /Safari\//.test(userAgent) &&
      !/(CriOS|FxiOS|EdgiOS|OPiOS|DuckDuckGo|GSA|FBAN|FBAV|Instagram|TikTok)/i.test(userAgent);
    message.textContent = isSafari
      ? "Tap Share (the square with an upward arrow) → Add to Home Screen → Add."
      : "Open this page in Safari, then tap Share (the square with an upward arrow) → Add to Home Screen → Add.";
    installButton.hidden = true;
    showBanner();
  }

  dismissButton.addEventListener("click", () => {
    dismissed = true;
    banner.hidden = true;
    try {
      window.localStorage.setItem(dismissedKey, "true");
    } catch (error) {
      console.warn("Could not save PWA install preference:", error);
    }
  });
})();
