function initTooltips() {
  document
    .querySelectorAll('[data-bs-toggle="tooltip"]')
    .forEach(function (el) {
      bootstrap.Tooltip.getOrCreateInstance(el);
    });
}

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
