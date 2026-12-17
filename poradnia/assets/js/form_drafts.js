// Drafts of forms with data-form-save, shared by the desktop and mobile versions.
// They can hold confidential legal questions, so they live only in the current
// tab and are removed once the form is sent or the user logs out.
(function () {
  var PREFIX = "form-";
  var PENDING = "form-draft-pending";

  function read(key) {
    try {
      return JSON.parse(sessionStorage.getItem(key));
    } catch (e) {
      return null; // Storage can be disabled or the draft malformed.
    }
  }

  function write(key, value) {
    try {
      sessionStorage.setItem(key, JSON.stringify(value));
    } catch (e) {
      // The form still works without a draft.
    }
  }

  function remove(key) {
    try {
      sessionStorage.removeItem(key);
    } catch (e) {}
  }

  function clearAll(type) {
    try {
      var storage = window[type];
      Object.keys(storage).forEach(function (key) {
        if (key.indexOf(PREFIX) === 0) {
          storage.removeItem(key);
        }
      });
    } catch (e) {}
  }

  function keyOf(form) {
    return PREFIX + form.getAttribute("data-form-save");
  }

  // Accepted forms answer with a redirect. Validation errors, server errors and
  // failed connections do not, so their drafts stay.
  function settleSubmitted() {
    var pending = read(PENDING);
    if (!pending) {
      return;
    }
    if (
      location.pathname.indexOf("/konta/") === 0 ||
      document.querySelector('input[type="password"]')
    ) {
      // The session expired: keep the draft until the form is sent again.
      remove(PENDING);
      return;
    }
    var navigation = performance.getEntriesByType("navigation")[0];
    if (
      navigation &&
      navigation.type === "navigate" &&
      navigation.redirectCount > 0
    ) {
      remove(pending.key);
    }
    remove(PENDING);
  }

  // On window, to run after handlers that may cancel the submission.
  window.addEventListener("submit", function (event) {
    var form = event.target;
    if (event.defaultPrevented) {
      return;
    }
    if (form.hasAttribute("data-form-save")) {
      write(PENDING, { key: keyOf(form) });
    } else if (/\/logout\/$/.test(form.action)) {
      clearAll("sessionStorage");
    }
  });

  // Earlier versions kept drafts in localStorage and never removed them.
  clearAll("localStorage");

  window.formDrafts = {
    load: function (form) {
      return read(keyOf(form)) || [];
    },
    save: function (form, values) {
      write(keyOf(form), values);
    },
    settleSubmitted: settleSubmitted,
  };
})();
