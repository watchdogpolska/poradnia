// Shared code of the popups with content loaded on click.
const modals = {
  FOCUSABLE:
    'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',

  // Call on keydown while the popup is open: Tab wraps around inside it.
  trapFocus(popup, event) {
    if (event.key !== "Tab") return;
    const focusable = [...popup.querySelectorAll(this.FOCUSABLE)];
    if (!focusable.length) return;

    const first = focusable.at(0);
    const last = focusable.at(-1);
    const active = document.activeElement;
    let target;
    if (event.shiftKey && active === first) {
      target = last;
    } else if (
      (!event.shiftKey && active === last) ||
      !popup.contains(active)
    ) {
      target = first;
    }
    if (target) {
      event.preventDefault();
      target.focus();
    }
  },

  // Show the modal already loaded into the container. When it closes, empty the
  // container and return focus to the trigger, which Bootstrap only does for
  // modals opened with data-bs-toggle.
  show(container, trigger) {
    const modal = container.querySelector(".modal");
    if (!modal) return;

    // Bootstrap puts aria-hidden on the modal after the hide transition. The
    // browser blocks that and logs a warning if focus is still inside.
    modal.addEventListener("hide.bs.modal", () => {
      if (modal.contains(document.activeElement)) {
        document.activeElement.blur();
      }
    });
    modal.addEventListener("hidden.bs.modal", () => {
      // Another modal may already be in the container, see closeOpen().
      if (!container.contains(modal)) return;
      bootstrap.Modal.getOrCreateInstance(modal).dispose();
      container.innerHTML = "";
      if (trigger?.isConnected) {
        trigger.focus();
      }
    });
    bootstrap.Modal.getOrCreateInstance(modal).show();
  },

  // Call before loading another modal into the container, or the backdrop of the
  // one that is still open would stay on the page.
  closeOpen(container) {
    const modal = container.querySelector(".modal.show");
    if (!modal) return;
    bootstrap.Modal.getOrCreateInstance(modal).hide();
    document
      .querySelectorAll(".modal-backdrop")
      .forEach((backdrop) => backdrop.remove());
    document.body.classList.remove("modal-open");
  },

  async fetchAndShow(url, container, trigger) {
    try {
      const response = await fetch(url, { credentials: "same-origin" });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const html = await response.text();
      this.closeOpen(container);
      container.innerHTML = html;
      this.show(container, trigger);
    } catch (error) {
      console.error("Popup failed:", error);
    }
  },
};

// Text of an attachment, loaded by htmx.
const ATTACHMENT_CONTAINER = "attachment-text-modal-container";

document.addEventListener("htmx:beforeSwap", (event) => {
  if (event.target.id === ATTACHMENT_CONTAINER) {
    modals.closeOpen(event.target);
  }
});

document.addEventListener("htmx:afterSwap", (event) => {
  if (event.target.id === ATTACHMENT_CONTAINER) {
    modals.show(event.target, event.detail.requestConfig.elt);
  }
});

// Advice summary (cases/_advice_summary_button.html). The button is also in table
// rows added after page load, which htmx does not process, hence no hx-get.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-advice-summary-url]");
  if (!button) return;
  event.preventDefault();
  modals.fetchAndShow(
    button.dataset.adviceSummaryUrl,
    document.getElementById("advice-summary-modal-container"),
    button,
  );
});
