const container = document.querySelector("[data-mobile-intake]");
const form = container?.querySelector("form[data-form-save]");
const errorSummary = container?.querySelector(".alert-danger[role='alert']");

// Reuse saved drafts while leaving bound values and validation errors intact.
const fields = [
  ...(form?.querySelectorAll('input[type="text"], textarea') ?? []),
];
const draftKey = form ? "form-" + form.dataset.formSave : null;
if (draftKey && !errorSummary) {
  try {
    const saved = new Map(
      (JSON.parse(localStorage.getItem(draftKey)) ?? []).map(
        ({ name, value }) => [name, value],
      ),
    );
    fields.forEach((field) => {
      if (saved.has(field.name)) field.value = saved.get(field.name);
    });
  } catch {
    // Storage can be disabled or a previous draft can be malformed.
  }
}

function saveDraft() {
  try {
    const values = fields.map(({ name, value }) => ({ name, value }));
    localStorage.setItem(draftKey, JSON.stringify(values));
  } catch {
    // The form still works when browser storage is unavailable.
  }
}

if (draftKey) form.addEventListener("input", saveDraft);
if (errorSummary) {
  errorSummary.tabIndex = -1;
  errorSummary.focus();
}

const reply =
  container?.matches("[data-focus-reply]") && form?.querySelector("textarea");
if (reply) {
  const focusEditor = (editor) => {
    if (errorSummary) return;
    editor.focus();
    editor.selection.setCursorLocation(editor.getBody(), 0);
  };
  const registerEditor = (editor) => {
    editor.on("input change undo redo", () => {
      editor.save();
      saveDraft();
    });
    if (editor.initialized) focusEditor(editor);
    else editor.once("init", () => focusEditor(editor));
  };
  const editor = window.tinymce?.get(reply.id);
  if (editor) registerEditor(editor);
  else {
    window.tinymce?.on("AddEditor", ({ editor: added }) => {
      if (added.id === reply.id) registerEditor(added);
    });
    if (!errorSummary) {
      reply.focus();
      reply.setSelectionRange(0, 0);
    }
  }
}

const picker = container?.querySelector("[data-file-picker]");
if (picker) {
  const input = picker.querySelector('input[type="file"]');
  const list = picker.querySelector("[data-file-list]");
  const clear = picker.querySelector("[data-file-clear]");
  const canSetFiles = typeof DataTransfer === "function";
  let selected = [];

  function showFiles() {
    list.replaceChildren(
      ...selected.map((file, index) => {
        const item = document.createElement("li");
        const name = document.createElement("span");
        name.textContent = file.name;
        item.append(name);
        if (canSetFiles) {
          const remove = document.createElement("button");
          remove.type = "button";
          remove.className = "mobile-file-remove";
          remove.textContent = picker.dataset.remove;
          remove.setAttribute(
            "aria-label",
            `${picker.dataset.removeFile} ${file.name}`,
          );
          remove.addEventListener("click", () => {
            selected.splice(index, 1);
            syncFiles();
            const buttons = list.querySelectorAll("button");
            (buttons[Math.min(index, buttons.length - 1)] ?? input).focus();
          });
          item.append(remove);
        }
        return item;
      }),
    );
    clear.hidden = selected.length === 0;
  }

  // DataTransfer keeps the native file input authoritative for multipart POSTs.
  function syncFiles() {
    const transfer = new DataTransfer();
    selected.forEach((file) => transfer.items.add(file));
    input.files = transfer.files;
    showFiles();
  }

  function addFiles(files) {
    for (const file of files) {
      if (
        !selected.some(
          (previous) =>
            previous.name === file.name &&
            previous.size === file.size &&
            previous.lastModified === file.lastModified,
        )
      ) {
        selected.push(file);
      }
    }
    syncFiles();
  }

  input.addEventListener("change", () => {
    if (canSetFiles) addFiles(input.files);
    else {
      selected = [...input.files];
      showFiles();
    }
  });
  if (canSetFiles) {
    picker.addEventListener("dragover", (event) => event.preventDefault());
    picker.addEventListener("drop", (event) => {
      event.preventDefault();
      addFiles(event.dataTransfer.files);
    });
  }
  clear.addEventListener("click", () => {
    input.value = "";
    selected = [];
    showFiles();
    input.focus();
  });
}
