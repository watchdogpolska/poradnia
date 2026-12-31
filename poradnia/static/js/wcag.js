// WCAG-mode-only script. Loaded in base.html only when ui_mode == "wcag",
// after script.min.js (needs Bootstrap/HTMX already loaded to hook their
// events).

// F004: fix the attachment-text modal's focus trap/Escape handling.
//
// base.html's own inline script already drives this modal through
// bootstrap.Modal's real API (.show()/.hide()), but that alone isn't
// enough here: Bootstrap 5's FocusTrap only recovers an escaped Tab via a
// 'focusin' event, and this modal sits right at the end of the page's
// focusable DOM (nothing comes after #attachment-text-modal-container in
// base.html). Tabbing past its one focusable child (the close button)
// moves focus to <body> - a state the browser reaches without ever firing
// 'focusin', so Bootstrap's own trap never gets a chance to correct it.
// Confirmed by reproducing this in isolation (a minimal page with just
// Bootstrap + this exact modal markup, outside the Django app) before
// writing this fix - it's a real gap in Bootstrap's FocusTrap for a modal
// with very few focusable children near the end of the document, not a
// one-off app bug. Once focus has left the modal this way, Escape also
// stops working, since Bootstrap's own Escape listener is bound to the
// modal element itself and a keydown on <body> never reaches it.
//
// This adds a redundant, explicit Tab-wrap + always-on Escape handler
// scoped to this one modal, layered on top of (not instead of) Bootstrap's
// own handling, plus an explicit focus-return to whichever attachment
// button opened the modal.
//
// The advice summary popup (#adviceSummaryModal, base.html's
// #advice-summary-modal-container) sits at the same end-of-document spot
// with a single close button, so it has the same gap and gets the same
// Tab-wrap/Escape handling. Its focus-return is done by base.html.
// The advice-detail AI popups (#aiScopeReasonModal and the four
// tag-helper popups, inline in advicer/_ai_suggestion_table.html) can
// likewise be the last focusable content on their page, so they are
// covered too; they are opened with data-bs-toggle, so Bootstrap itself
// returns focus to the trigger. The advice form's fetched tag-helper
// popup (#adviceTagHelperModal, advicer/static/advicer/advice_form.js) is
// inserted right after the form, so it is not the last focusable content;
// it is listed for the Escape handling. advice_form.js returns its focus.
(function () {
  var MODAL_ID = "attachmentTextModal";
  var MODAL_IDS = [
    MODAL_ID,
    "adviceSummaryModal",
    "aiScopeReasonModal",
    "aiIssuesHelperModal",
    "aiAreaHelperModal",
    "aiPersonKindHelperModal",
    "aiInstitutionKindHelperModal",
    "adviceTagHelperModal",
  ];
  var TRIGGER_SELECTOR = '[hx-target="#attachment-text-modal-container"]';
  var lastTrigger = null;

  document.addEventListener("click", function (event) {
    var trigger = event.target.closest(TRIGGER_SELECTOR);
    if (trigger) {
      lastTrigger = trigger;
    }
  });

  document.addEventListener("hidden.bs.modal", function (event) {
    if (event.target.id === MODAL_ID && lastTrigger) {
      lastTrigger.focus();
    }
  });

  function getModal() {
    for (var i = 0; i < MODAL_IDS.length; i++) {
      var modal = document.getElementById(MODAL_IDS[i]);
      if (isOpen(modal)) {
        return modal;
      }
    }
    return null;
  }

  function isOpen(modal) {
    return !!modal && modal.classList.contains("show");
  }

  document.addEventListener("keydown", function (event) {
    var modal = getModal();
    if (!isOpen(modal)) {
      return;
    }

    if (event.key === "Escape") {
      bootstrap.Modal.getOrCreateInstance(modal).hide();
      return;
    }

    if (event.key !== "Tab") {
      return;
    }

    var focusable = modal.querySelectorAll(
      'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
    );
    if (focusable.length === 0) {
      return;
    }

    var first = focusable[0];
    var last = focusable[focusable.length - 1];

    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    } else if (!modal.contains(document.activeElement)) {
      event.preventDefault();
      first.focus();
    }
  });
})();

// DAL ("Alight") autocomplete widget: missing role/aria-controls/names.
//
// django-autocomplete-light's dal_alight package (a stock pinned PyPI
// release, not a Piotr-owned fork - requirements/base.txt) renders
// <autocomplete-select-input> custom elements. Their connectedCallback()
// (read directly from site-packages/dal_alight/static/dal_alight/
// autocomplete-light.js) sets aria-haspopup="listbox", aria-autocomplete=
// "list" and aria-expanded on the inner <input slot="input">, but never
// sets role="combobox" - required by ARIA for those three attributes to
// be valid on an element whose implicit role is otherwise plain "textbox"
// (axe-core: aria-allowed-attr). That same input also has no accessible
// name of its own: crispy-forms renders a real <label for="id_X"> next to
// every one of these widgets (confirmed across every usage site in this
// app - case/letter/advice filters, permission forms), but for="id_X"
// targets the *original* <select id="id_X"> dal_alight hides and
// replaces, not the visible text input users actually type into
// (axe-core: aria-input-field-name). Adding role="combobox" then exposed
// a second, consequential gap: ARIA requires a combobox to carry
// aria-controls pointing at the popup it owns (axe-core:
// aria-required-attr), but boxBuild() creates that popup (a bare
// <div role="listbox">, never nested inside the custom element - it's
// appended straight to <body> on first open) without ever giving it an
// id, so there's nothing to point aria-controls at and the box itself
// has no name either (also aria-input-field-name, on the box this time).
//
// No Django template to override here - dal_alight ships no templates at
// all, only this JS (confirmed by listing the installed package's files).
// The custom element finishes its async upgrade at an unpredictable time
// (connectedCallback retries every 100ms for up to 2s waiting for its
// children to exist) and sets its own data-bound="true" marker once
// done - that's the one reliable "it's ready" signal, so this patches on
// that signal via MutationObserver rather than guessing a fixed delay.
// The popup box has no such marker and isn't created until first opened
// (boxBuild(), called lazily from draw()) - watched separately below via
// a childList observer on <body>, identifying which input a newly
// -appended box belongs to via the one input draw() just set
// aria-expanded="true" on in the same synchronous call (confirmed by
// reading draw()'s only two call sites - always a direct, synchronous
// reaction to that same instance's own input/keyboard event, never a
// decoupled/deferred call, so at most one input can be mid-open at once).
(function () {
  var boxIdCounter = 0;

  function labelTextFor(customEl) {
    var wrapper = customEl.closest('[id^="div_id_"]');
    var label = wrapper && wrapper.querySelector("label");
    return label ? label.textContent.trim() : null;
  }

  function patchInput(customEl) {
    var input = customEl.querySelector('[slot="input"]');
    if (!input || input.tagName !== "INPUT" || input.hasAttribute("role")) {
      return;
    }
    input.setAttribute("role", "combobox");
    var text = labelTextFor(customEl);
    if (text) {
      input.setAttribute("aria-label", text);
    }
  }

  function patchBox(box) {
    if (box.hasAttribute("aria-label")) {
      return;
    }
    var input = document.querySelector(
      'autocomplete-select-input input[aria-expanded="true"]',
    );
    if (!input) {
      return;
    }
    var id = "wcag-dal-box-" + ++boxIdCounter;
    box.setAttribute("id", id);
    input.setAttribute("aria-controls", id);
    var text = input.getAttribute("aria-label");
    if (text) {
      box.setAttribute("aria-label", text);
    }
  }

  document
    .querySelectorAll('autocomplete-select-input[data-bound="true"]')
    .forEach(patchInput);

  new MutationObserver(function (mutations) {
    mutations.forEach(function (mutation) {
      var target = mutation.target;
      if (
        target.tagName === "AUTOCOMPLETE-SELECT-INPUT" &&
        target.getAttribute("data-bound") === "true"
      ) {
        patchInput(target);
      }
    });
  }).observe(document.body, {
    attributes: true,
    attributeFilter: ["data-bound"],
    subtree: true,
  });

  new MutationObserver(function (mutations) {
    mutations.forEach(function (mutation) {
      mutation.addedNodes.forEach(function (node) {
        if (
          node.nodeType === 1 &&
          node.classList.contains("autocomplete-light-box")
        ) {
          patchBox(node);
        }
      });
    });
  }).observe(document.body, { childList: true });
})();

// Tooltip-triggering icons: aria-label on an element with no valid role.
//
// project.js's initTooltips() calls bootstrap.Tooltip.getOrCreateInstance()
// on every [data-bs-toggle="tooltip"] element on the page. Bootstrap's own
// Tooltip._fixTitle() (node_modules/bootstrap/js/src/tooltip.js:486-499)
// then unconditionally copies that element's title into aria-label whenever
// the element has no text content of its own - which is every icon-only
// <i> in this app using this pattern (originally flagged narrowly as F008,
// scoped to just _involved_in.html's per-staff permission icon, but the
// exact same aria-label-on-a-roleless-<i> defect fires on all 15
// [data-bs-toggle="tooltip"] icons app-wide: case_table.html/case_filter.html's
// filter-legend help icons, events_table.html's equivalents, and
// _attachments_dropzone.html's multi-select hint - confirmed by reading
// Bootstrap's source rather than guessing, since the aria-label is injected
// by Bootstrap at runtime, not present in any of these templates' own
// markup). <i> has no implicit ARIA role, so aria-label on it is invalid
// per axe-core's aria-prohibited-attr - the fix is the same one F008 already
// specified (role="img"), just applied to every such icon rather than one.
// Both this script tag and script.min.js's sit in base.html *above*
// {% block content %}, so their own top-level code runs mid-parse, before
// any of these icons exist in the DOM yet - this has to wait for
// DOMContentLoaded like project.js's initTooltips() does (confirmed live:
// an earlier version of this patch ran too early and fixed nothing). No
// MutationObserver needed on top of that: initTooltips() runs once, only
// on DOMContentLoaded, and is never re-run after an HTMX swap (checked -
// no htmx:afterSwap listener calls it anywhere), so a tooltip icon added
// by a later swap would never get Bootstrap's _fixTitle() treatment
// either - there's no dynamically-added instance of this bug to catch.
// Ordering within DOMContentLoaded's own listener queue is registration
// order: script.min.js's tag precedes this one in base.html, so
// initTooltips() (and therefore _fixTitle()) always runs first.
function patchTooltipIcons() {
  document
    .querySelectorAll('[data-bs-toggle="tooltip"]')
    .forEach(function (el) {
      if (el.tagName === "I" && !el.hasAttribute("role")) {
        el.setAttribute("role", "img");
      }
    });
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", patchTooltipIcons);
} else {
  patchTooltipIcons();
}

// Bootstrap's .table-responsive wrapper (dashboard/_report_table.html) can
// scroll horizontally on narrow viewports but has no way to receive focus,
// so keyboard users can't scroll it at all (axe-core:
// scrollable-region-focusable). Only fires on dashboard's own report
// tables in practice - the 5 *_datatables.js-driven tables also sit inside
// a .table-responsive wrapper, but DataTables' own scrollX:true markup
// (.dt-scroll-body) is what actually scrolls there, confirmed by this
// exact rule never firing on any of those pages in axe_run.js. Same
// DOMContentLoaded gating as patchTooltipIcons above, same reason. Unlike
// patchTooltipIcons it is also re-run after every HTMX swap: the dashboard's
// Cases/Tags/Courts tabs and their year selects load their tables via htmx
// after DOMContentLoaded (confirmed by axe_run.js on
// staff_dashboard_tags_tab, mobile). The tabindex check keeps it idempotent.
function patchScrollableTables() {
  document.querySelectorAll(".table-responsive").forEach(function (el) {
    if (el.hasAttribute("tabindex")) {
      return;
    }
    el.setAttribute("tabindex", "0");
    el.setAttribute("role", "region");
    var wrapper = el.closest(".dashboard-table-wrapper");
    var heading = wrapper
      ? wrapper.querySelector(".dashboard-table-title")
      : document.querySelector("main :is(h1, h2, h3)");
    if (heading) {
      el.setAttribute(
        "aria-label",
        heading.textContent.trim().replace(/:$/, ""),
      );
    }
  });
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", patchScrollableTables);
} else {
  patchScrollableTables();
}
document.addEventListener("htmx:afterSettle", patchScrollableTables);

// Two libraries label a plain div, which screen readers may ignore.
// - With scrollX, DataTables keeps an invisible copy of the table header in
//   the table body to set the column widths, and makes it again on every draw.
//   Its sort controls keep the label but not the role. The visible header has
//   the real controls, so the copy needs no label.
// - The resize handle of TinyMCE takes focus and arrow keys, but has no role.
function patchLabelsWithoutRole() {
  document
    .querySelectorAll(".dt-scroll-sizing .dt-column-order[aria-label]")
    .forEach(function (el) {
      el.removeAttribute("aria-label");
    });
  document
    .querySelectorAll(".tox-statusbar__resize-handle:not([role])")
    .forEach(function (el) {
      el.setAttribute("role", "button");
    });
}
patchLabelsWithoutRole();
new MutationObserver(patchLabelsWithoutRole).observe(document.body, {
  attributes: true,
  attributeFilter: ["aria-label"],
  childList: true,
  subtree: true,
});

// Messages for screen readers. A text that is set while the page is still being
// changed is often not read, so it is set a moment later.
const ANNOUNCEMENT_DELAY = 300;
const ANNOUNCEMENT_LIFETIME = 10000;

function createAnnouncer(getRegion) {
  let timer;
  return (text) => {
    const region = getRegion();
    clearTimeout(timer);
    region.textContent = "";
    timer = setTimeout(() => {
      region.textContent = text;
      // Do not leave it for someone who reads the page line by line.
      timer = setTimeout(
        () => (region.textContent = ""),
        ANNOUNCEMENT_LIFETIME,
      );
    }, ANNOUNCEMENT_DELAY);
  };
}

let pageRegion;
const announce = createAnnouncer(() => {
  if (!pageRegion) {
    pageRegion = document.createElement("div");
    pageRegion.className = "visually-hidden";
    pageRegion.setAttribute("role", "status");
    document.body.append(pageRegion);
  }
  return pageRegion;
});

// After a form is sent the page loads again from the top. Nothing says that there
// are errors, or that the data was saved.
function announceResultOfForm() {
  const errors = document.querySelector("main .alert-danger[tabindex='-1']");
  if (errors) {
    errors.focus();
    return;
  }
  const messages = document.querySelectorAll(
    ".content > [role='status'] .alert",
  );
  if (messages.length) {
    announce([...messages].map((el) => el.textContent.trim()).join(" "));
  }
}
if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", announceResultOfForm);
} else {
  announceResultOfForm();
}

// The number of results in the search window. The window is modal, so the
// message has to be inside it.
const announceSearch = createAnnouncer(() =>
  document.querySelector(".navsearch [role='status']"),
);
document.addEventListener("htmx:afterSwap", (event) => {
  const results = event.target;
  if (!results.matches(".navsearch__results")) return;
  const count = results.querySelectorAll("a").length;
  if (document.getElementById("search").value) {
    announceSearch(count ? `Liczba wyników: ${count}` : "Brak wyników");
  }
});

// Sorting, filtering and changing the page of a table. The first draw is a part
// of loading the page.
const tableSorting = new WeakMap();

function getSorting(container) {
  const header = container.querySelector(
    ".dt-scroll-head th:is([aria-sort='ascending'], [aria-sort='descending'])",
  );
  if (!header) return "brak";
  const title = header.querySelector(".dt-column-title") ?? header;
  const isAscending = header.getAttribute("aria-sort") === "ascending";
  return `${title.textContent.trim()}, ${isAscending ? "rosnąco" : "malejąco"}`;
}

document.addEventListener("draw", (event) => {
  const container = event.target.closest(".dt-container");
  const info = container?.querySelector(".dt-info");
  if (!info) return;
  // The library makes this text a live region, but it is often not read.
  info.removeAttribute("aria-live");
  info.removeAttribute("role");

  const sorting = getSorting(container);
  const previous = tableSorting.get(container);
  tableSorting.set(container, sorting);
  if (previous === undefined) return;
  const change = sorting === previous ? "" : `Sortowanie: ${sorting}. `;
  announce(change + info.textContent);
});
