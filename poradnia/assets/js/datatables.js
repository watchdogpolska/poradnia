// Shared setup of the tables in the *_datatables.js files. `name` is the last
// part of the table id. Every "check_*" checkbox in .filters is sent to the
// server as 1 or 0, without the prefix. Options:
// - extraData: functions that return more values to send,
// - onFilterCell: extra setup of a cell in the row with column filters,
// - capWrapper: false when .filters is taller than the window, as #tableWrapper
//   does not scroll and its content would spill over the page footer.
const DATATABLE_LANGUAGE = {
  processing: "Przetwarzanie...",
  search: "Szukaj:",
  lengthMenu: "Pokaż _MENU_ pozycji",
  info: "Pozycje od _START_ do _END_ z _TOTAL_ łącznie",
  infoEmpty: "Pozycji 0 z 0 dostępnych",
  infoFiltered: "(filtrowanie spośród _MAX_ dostępnych pozycji)",
  infoPostFix: "",
  loadingRecords: "Wczytywanie...",
  zeroRecords: "Nie znaleziono pasujących pozycji",
  emptyTable: "Brak danych",
  paginate: {
    first: "Pierwsza",
    previous: "Poprzednia",
    next: "Następna",
    last: "Ostatnia",
  },
  aria: {
    orderable: ": aktywuj, by posortować kolumnę",
    orderableRemove: ": aktywuj, by usunąć sortowanie",
    orderableReverse: ": aktywuj, by odwrócić sortowanie",
    paginate: {
      first: "Pierwsza",
      previous: "Poprzednia",
      next: "Następna",
      last: "Ostatnia",
    },
  },
};

function setUpFilterCell(cell) {
  cell.style.padding = "0";
  const control = cell.querySelector("input[type=text], select");
  if (!control) return;

  if (control.matches("input")) {
    control.style.width = "100%";
    control.style.boxSizing = "border-box";
  }
  // The library renders filter controls without an accessible name.
  const header = cell.closest("thead").rows[0].cells[cell.cellIndex];
  control.setAttribute("aria-label", header.textContent.trim());
}

function initDatatable(
  name,
  url,
  { extraData = {}, capWrapper = true, onFilterCell } = {},
) {
  document.addEventListener("DOMContentLoaded", () => {
    const table = document.getElementById(`datatable_${name}`);
    if (!table) return;

    const wrapper = document.getElementById("tableWrapper");
    const maxHeight = window.innerHeight - wrapper.getBoundingClientRect().top;
    if (capWrapper) {
      wrapper.style.maxHeight = `${maxHeight}px`;
    }

    table.addEventListener("initComplete", () => {
      wrapper
        .querySelectorAll("tr.datatable-column-filter-row th")
        .forEach((cell) => {
          setUpFilterCell(cell);
          onFilterCell?.(cell);
        });
    });

    const filters = document.querySelector(".filters");
    const checkboxes = filters?.querySelectorAll("input[name^='check_']") ?? [];
    const checkboxData = Object.fromEntries(
      [...checkboxes].map((checkbox) => [
        checkbox.name.replace("check_", ""),
        () => (checkbox.checked ? 1 : 0),
      ]),
    );

    AjaxDatatableViewUtils.initialize_table(
      table,
      url,
      {
        processing: true,
        serverSide: true,
        autoWidth: true,
        full_row_select: false,
        a11y_mode: document.documentElement.dataset.uiMode === "wcag",
        // Group the length selector/search box, and the info/paging controls,
        // each into one row (default dom string stacks every feature separately).
        dom: '<"toolbar"><"dt-top-row"lf>rt<"dt-bottom-row"ip>',
        scrollX: true,
        scrollY: maxHeight - 250,
        language: DATATABLE_LANGUAGE,
      },
      { ...checkboxData, ...extraData },
    );

    filters?.addEventListener("change", () => {
      AjaxDatatableViewUtils.redraw_table(table);
    });
  });
}
