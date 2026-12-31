document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll(".datetimeinput").forEach(function (item) {
    new Pikaday({
      field: item,
      firstDay: 1,
      format: "DD.MM.YYYY HH:mm:ss",
      minDate: new Date("2000-01-01"),
      maxDate: new Date("2040-12-31"),
      yearRange: [2000, 2040],
      showTime: true,
      use24hour: true,
    });
  });
});

function initTooltips() {
  document
    .querySelectorAll('[data-bs-toggle="tooltip"]')
    .forEach(function (el) {
      bootstrap.Tooltip.getOrCreateInstance(el);
    });
}

// Closes a tooltip without moving the mouse or the focus (WCAG 1.4.13).
document.addEventListener("keydown", function (event) {
  if (event.key !== "Escape") return;
  document
    .querySelectorAll('[data-bs-toggle="tooltip"][aria-describedby]')
    .forEach(function (el) {
      bootstrap.Tooltip.getInstance(el)?.hide();
    });
});

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initTooltips);
} else {
  initTooltips();
}

function initFormSave() {
  function findByName(inputs, name) {
    return inputs.find(function (el) {
      return el.name == name;
    });
  }

  function loadInitalData(inputs, form) {
    try {
      formDrafts.load(form).forEach(function (inputData) {
        var input = findByName(inputs, inputData.name);
        if (input) {
          input.value = inputData.value;
        }
      });
    } catch (e) {}
  }

  function serializeForm(inputs) {
    return inputs.map(function (input) {
      return { name: input.name, value: input.value };
    });
  }

  function setupListeners(inputs, form) {
    inputs.forEach(function (input) {
      input.addEventListener("input", function () {
        formDrafts.save(form, serializeForm(inputs));
      });
    });
  }

  formDrafts.settleSubmitted();

  var forms = Array.from(document.querySelectorAll("[data-form-save]"));

  forms.forEach(function (element) {
    var inputs = Array.from(
      element.querySelectorAll('input:not([type="hidden"]), textarea'),
    );
    loadInitalData(inputs, element);
    setupListeners(inputs, element);
  });
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", initFormSave);
} else {
  initFormSave();
}
