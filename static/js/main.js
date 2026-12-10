document.addEventListener("DOMContentLoaded", function () {
  function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text);
    }

    var temporaryInput = document.createElement("textarea");
    temporaryInput.value = text;
    temporaryInput.setAttribute("readonly", "");
    temporaryInput.style.position = "fixed";
    temporaryInput.style.opacity = "0";
    document.body.appendChild(temporaryInput);
    temporaryInput.select();
    var copied = document.execCommand("copy");
    temporaryInput.remove();
    return copied ? Promise.resolve() : Promise.reject(new Error("Clipboard copy failed."));
  }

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

  var registrationForm = document.querySelector('form[action$="/register"]');
  if (registrationForm) {
    var fullNameInput = registrationForm.querySelector("#full_name");
    var phoneInput = registrationForm.querySelector("#phone");

    if (fullNameInput) {
      function validateFullName() {
        var value = fullNameInput.value.trim();
        var hasLetter = /\p{L}/u.test(value);
        var characterCount = Array.from(value).length;
        var valid = !value || (characterCount >= 2 && hasLetter);
        fullNameInput.setCustomValidity(
          valid ? "" : "Enter a name with at least two characters and a letter."
        );
      }

      fullNameInput.addEventListener("input", validateFullName);
      validateFullName();
    }

    if (phoneInput) {
      function validatePhone() {
        var digitCount = phoneInput.value.replace(/\D/g, "").length;
        var valid = !phoneInput.value ||
          (!phoneInput.validity.patternMismatch && digitCount >= 7 && digitCount <= 15);
        phoneInput.setCustomValidity(
          valid ? "" : "Use 7–15 digits and only standard phone separators."
        );
      }

      phoneInput.addEventListener("input", validatePhone);
      validatePhone();
    }
  }

  document.querySelectorAll(".alert").forEach(function (alert) {
    window.setTimeout(function () {
      if (alert.classList.contains("show")) {
        bootstrap.Alert.getOrCreateInstance(alert).close();
      }
    }, 5500);
  });

  document.querySelectorAll("[data-copy-code]").forEach(function (button) {
    button.addEventListener("click", function () {
      var code = button.dataset.copyCode;
      var originalContent = button.innerHTML;
      copyToClipboard(code).then(function () {
        button.innerHTML = '<i class="bi bi-check2 me-1"></i>Copied';
        window.setTimeout(function () {
          button.innerHTML = originalContent;
        }, 1600);
      }).catch(function () {
        button.textContent = "Copy failed — select code";
      });
    });
  });

  var groupDashboard = document.querySelector("[data-group-dashboard]");
  if (groupDashboard) {
    var groupCards = Array.from(groupDashboard.querySelectorAll("[data-group-card]"));
    var groupSections = Array.from(groupDashboard.querySelectorAll("[data-group-section]"));
    groupDashboard.querySelectorAll("[data-group-filter]").forEach(function (button) {
      button.addEventListener("click", function () {
        var filter = button.dataset.groupFilter;
        groupCards.forEach(function (card) {
          card.hidden = filter !== "all" && card.dataset.groupStatus !== filter;
        });
        groupSections.forEach(function (section) {
          section.hidden = !section.querySelector("[data-group-card]:not([hidden])");
        });
        groupDashboard.querySelectorAll("[data-group-filter]").forEach(function (filterButton) {
          var isActive = filterButton === button;
          filterButton.classList.toggle("active", isActive);
          filterButton.setAttribute("aria-pressed", isActive ? "true" : "false");
        });
      });
    });
  }

  document.querySelectorAll("[data-confirm-delete]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm("Delete this split? Its shares and balances will be recalculated.")) {
        event.preventDefault();
      }
    });
  });

  document.querySelectorAll("[data-confirm-leave]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm("Leave this group? Your ledger history will remain visible to its members.")) {
        event.preventDefault();
      }
    });
  });

  document.querySelectorAll('[data-auto-show="true"]').forEach(function (modal) {
    bootstrap.Modal.getOrCreateInstance(modal).show();
  });

  document.querySelectorAll("[data-select-all-members]").forEach(function (selectAll) {
    var picker = selectAll.closest(".modal-body").querySelector(".share-member-picker");
    var memberInputs = Array.from(picker.querySelectorAll('input[name="member_ids"]'));

    selectAll.addEventListener("change", function () {
      memberInputs.forEach(function (input) {
        input.checked = selectAll.checked;
      });
    });

    memberInputs.forEach(function (input) {
      input.addEventListener("change", function () {
        selectAll.checked = memberInputs.every(function (memberInput) {
          return memberInput.checked;
        });
        selectAll.indeterminate = !selectAll.checked && memberInputs.some(function (memberInput) {
          return memberInput.checked;
        });
      });
    });

  });

  var editSplitModal = document.getElementById("editSplitModal");
  if (editSplitModal) {
    editSplitModal.addEventListener("show.bs.modal", function (event) {
      var trigger = event.relatedTarget;
      if (!trigger) return;

      var form = editSplitModal.querySelector("[data-edit-split-form]");
      var memberIds = (trigger.dataset.memberIds || "").split(",").filter(Boolean);
      var memberInputs = Array.from(form.querySelectorAll('input[name="member_ids"]'));
      form.action = "/groups/" + form.dataset.groupId + "/splits/" + trigger.dataset.splitId + "/edit";
      form.querySelector("#editSplitTitle").value = trigger.dataset.splitTitle;
      form.querySelector("#editSplitAmount").value = trigger.dataset.splitAmount;
      memberInputs.forEach(function (input) {
        input.checked = memberIds.includes(input.value);
      });

      var selectAll = form.querySelector("[data-select-all-members]");
      selectAll.checked = memberInputs.every(function (input) { return input.checked; });
      selectAll.indeterminate = !selectAll.checked && memberInputs.some(function (input) { return input.checked; });
    });
  }

  var settlementModal = document.getElementById("settlePaymentModal");
  if (settlementModal) {
    settlementModal.addEventListener("show.bs.modal", function (event) {
      var trigger = event.relatedTarget;
      if (!trigger) return;
      var payeeId = trigger.dataset.payeeId;
      var payeeName = trigger.dataset.payeeName;
      var recommendedAmount = trigger.dataset.recommendedAmount;
      settlementModal.querySelector("#settlementPayeeId").value = payeeId;
      settlementModal.querySelector("#settlementAmount").value = recommendedAmount;
      settlementModal.querySelector("#settlementAmount").max = recommendedAmount;
      settlementModal.querySelector("#settlementNote").value = "";
      settlementModal.querySelector("#settlementConfirmCopy").textContent =
        "You’re recording a payment to " + payeeName + ".";
      settlementModal.querySelector("#settlementAmountHint").textContent =
        "Suggested amount: ₹" + recommendedAmount + ". You can record a smaller partial payment.";
    });
  }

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
