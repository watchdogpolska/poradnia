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
// assigned scope is still a choice).
(function () {
  // Placed right after the form, not at the end of <body>: Bootstrap's
  // focus trap only recovers an escaped Tab via a "focusin" on something
  // outside the modal, so the modal must not be the last focusable content
  // in the document (cf. the #adviceSummaryModal note in wcag.js).
  function getContainer(button) {
    const id = "advice-tag-helper-modal-container";
    let container = document.getElementById(id);
    if (!container) {
      container = document.createElement("div");
      container.id = id;
      const form = button.closest("form");
      if (form) {
        form.after(container);
      } else {
        document.body.append(container);
      }
    }
    return container;
  }

  document.addEventListener("click", (event) => {
    const button = event.target.closest("[data-tag-helper-url]");
    if (!button) return;
    event.preventDefault();
    const url = new URL(button.dataset.tagHelperUrl, window.location.href);
    const scope = document.getElementById("id_scope");
    if (scope?.value) {
      url.searchParams.set("scope", scope.value);
    }
    modals.fetchAndShow(url, getContainer(button), button);
  });
})();
