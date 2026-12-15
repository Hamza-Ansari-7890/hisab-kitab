document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("[data-payment-mode]").forEach(function (modeSelect) {
    var form = modeSelect.closest("form");
    var appSelect = form && form.querySelector("[data-upi-app-select]");
    var upiFields = form && form.querySelector("[data-upi-fields]");
    var customFields = form && form.querySelector("[data-custom-upi-fields]");
    if (!appSelect || !upiFields) return;

    function updatePaymentFields() {
      var isUpi = modeSelect.value === "UPI";
      upiFields.hidden = !isUpi;
      appSelect.required = isUpi;
      if (customFields) {
        customFields.hidden = !isUpi || appSelect.value !== "Other UPI";
      }
    }

    modeSelect.addEventListener("change", updatePaymentFields);
    appSelect.addEventListener("change", updatePaymentFields);
    updatePaymentFields();
  });

  document.querySelectorAll("[data-password-toggle]").forEach(function (button) {
    button.addEventListener("click", function () {
      var input = document.getElementById(button.dataset.passwordToggle);
      if (!input) return;
      var showing = input.type === "password";
      input.type = showing ? "text" : "password";
      button.setAttribute("aria-label", showing ? "Hide password" : "Show password");
      button.innerHTML = showing
        ? '<i class="bi bi-eye-slash"></i>'
        : '<i class="bi bi-eye"></i>';
    });
  });

  document.querySelectorAll(".alert").forEach(function (alert) {
    window.setTimeout(function () {
      if (alert.classList.contains("show")) {
        bootstrap.Alert.getOrCreateInstance(alert).close();
      }
    }, 5500);
  });

  document.querySelectorAll("[data-confirm-delete]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      var confirmation = form.dataset.confirmMessage ||
        "Delete this personal expense?";
      if (!window.confirm(confirmation)) {
        event.preventDefault();
      }
    });
  });

  document.querySelectorAll('[data-auto-show="true"]').forEach(function (modal) {
    bootstrap.Modal.getOrCreateInstance(modal).show();
  });

  document.querySelectorAll('form[method="post"]').forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (event.defaultPrevented) return;
      if (form.dataset.submitting === "true") {
        event.preventDefault();
        return;
      }
      if (!form.checkValidity()) {
        event.preventDefault();
        form.reportValidity();
        return;
      }

      form.dataset.submitting = "true";
      form.setAttribute("aria-busy", "true");
      var submitters = Array.from(
        form.querySelectorAll('button[type="submit"], input[type="submit"]')
      );
      var activeSubmitter = event.submitter || submitters[0];
      submitters.forEach(function (button) {
        button.dataset.wasDisabled = button.disabled ? "true" : "false";
        if (button === activeSubmitter) {
          var loadingText = button.dataset.loadingText || "Submitting...";
          if (button.tagName === "BUTTON") {
            button.dataset.originalHtml = button.innerHTML;
            button.innerHTML =
              '<span class="spinner-border spinner-border-sm me-2" aria-hidden="true"></span>' +
              loadingText;
          } else {
            button.dataset.originalValue = button.value;
            button.value = loadingText;
          }
        }
        button.disabled = true;
      });
    });
  });

  window.addEventListener("pageshow", function () {
    document.querySelectorAll('form[data-submitting="true"]').forEach(function (form) {
      delete form.dataset.submitting;
      form.removeAttribute("aria-busy");
      form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(function (button) {
        if (button.dataset.originalHtml !== undefined) {
          button.innerHTML = button.dataset.originalHtml;
          delete button.dataset.originalHtml;
        }
        if (button.dataset.originalValue !== undefined) {
          button.value = button.dataset.originalValue;
          delete button.dataset.originalValue;
        }
        button.disabled = button.dataset.wasDisabled === "true";
        delete button.dataset.wasDisabled;
      });
    });
  });
});
