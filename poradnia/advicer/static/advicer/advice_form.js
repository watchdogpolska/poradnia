// Advice form: issues and areas depend on the selected scope (their
// autocompletes forward it), so changing the scope clears any already
// selected issues/areas and announces it via the #advice-scope-status
// live region.
document.addEventListener("DOMContentLoaded", function () {
  var scope = document.getElementById("id_scope");
  var status = document.getElementById("advice-scope-status");
  if (!scope) return;

  scope.addEventListener("change", function () {
    var cleared = false;
    ["id_issues", "id_area"].forEach(function (id) {
      var select = document.getElementById(id);
      var widget = select && select.closest("autocomplete-select");
      if (!widget) return;
      Array.from(widget.selected).forEach(function (choice) {
        widget.choiceUnselect(choice);
        cleared = true;
      });
    });
    if (cleared && status) {
      // Reset first so repeating the same message is announced again.
      status.textContent = "";
      setTimeout(function () {
        status.textContent = status.dataset.clearedMessage;
      }, 100);
    }
  });
});

// Tag-helper popups (advicer/_tag_helper_list_button.html): each info button
// next to a classification field's label fetches the list of that field's
// choices with their tag helpers. The currently selected scope goes along,
// since the issues/areas on offer depend on it (and an inactive, already
// assigned scope is still a choice). Same fetch + bootstrap.Modal pattern
// as the advice summary popup in base.html, incl. returning focus to the
// trigger, which Bootstrap doesn't do for a modal shown via .show().
(function () {
  var MODAL_ID = "adviceTagHelperModal";
  var trigger = null;

  // Placed right after the form, not at the end of <body>: Bootstrap's
  // focus trap only recovers an escaped Tab via a "focusin" on something
  // outside the modal, so the modal must not be the last focusable content
  // in the document (cf. the #adviceSummaryModal note in wcag.js).
  function container(anchor) {
    var el = document.getElementById("advice-tag-helper-modal-container");
    if (!el) {
      el = document.createElement("div");
      el.id = "advice-tag-helper-modal-container";
      var form = anchor && anchor.closest("form");
      if (form) {
        form.after(el);
      } else {
        document.body.appendChild(el);
      }
    }
    return el;
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-tag-helper-url]");
    if (!button) return;
    event.preventDefault();
    trigger = button;
    var url = new URL(button.dataset.tagHelperUrl, window.location.href);
    var scope = document.getElementById("id_scope");
    if (scope && scope.value) {
      url.searchParams.set("scope", scope.value);
    }
    fetch(url, { credentials: "same-origin" })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("HTTP " + response.status);
        }
        return response.text();
      })
      .then(function (html) {
        container(button).innerHTML = html;
        bootstrap.Modal.getOrCreateInstance(
          document.getElementById(MODAL_ID),
        ).show();
      })
      .catch(function (error) {
        console.error("Tag helper popup failed:", error);
      });
  });

  // Don't leave focus inside a modal that is becoming aria-hidden.
  document.addEventListener("hide.bs.modal", function (event) {
    if (
      event.target.id === MODAL_ID &&
      event.target.contains(document.activeElement)
    ) {
      document.activeElement.blur();
    }
  });

  document.addEventListener("hidden.bs.modal", function (event) {
    if (event.target.id !== MODAL_ID) return;
    bootstrap.Modal.getOrCreateInstance(event.target).dispose();
    container().innerHTML = "";
    if (trigger && document.body.contains(trigger)) {
      trigger.focus();
    }
    trigger = null;
  });
})();
