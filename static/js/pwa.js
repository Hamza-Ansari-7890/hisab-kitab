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

  let deferredInstallPrompt = null;
  let dismissed = false;
  const showBanner = () => {
    if (!dismissed) banner.hidden = false;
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

  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const isStandalone = window.matchMedia("(display-mode: standalone)").matches ||
    navigator.standalone === true;

  if (isIOS && !isStandalone) {
    message.textContent = "To install, tap Share, then Add to Home Screen.";
    installButton.hidden = true;
    showBanner();
  }

  dismissButton.addEventListener("click", () => {
    dismissed = true;
    banner.hidden = true;
  });
})();
