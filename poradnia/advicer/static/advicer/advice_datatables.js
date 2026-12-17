document.addEventListener("DOMContentLoaded", function () {
  const table1 = document.getElementById("datatable_advices");
  if (!table1) return;
  const tableWrapper = document.getElementById("tableWrapper");
  const tableTop = tableWrapper.getBoundingClientRect().top;
  const viewportHeight = window.innerHeight;
  const maxHeight = viewportHeight - tableTop;
  tableWrapper.style.maxHeight = maxHeight + "px";
  // Subscribe "initComplete" event
  table1.addEventListener("initComplete", function () {
    // Code to resize input fields
    const filterRowCells = tableWrapper.querySelectorAll(
      "tr.datatable-column-filter-row th",
    );
    filterRowCells.forEach(function (th) {
      th.style.padding = "0";
      const input = th.querySelector("input[type=text]");
      if (input) {
        input.style.width = "100%";
        input.style.boxSizing = "border-box";
      }
      const select = th.querySelector("select");
      if (select) {
        select.style.boxSizing = "border-box";
        select.style.width = "100%";
        // The library's "no filter" option is blank; next to the "(brak)"
        // options that reads as "empty value", so label it explicitly.
        const allOption = select.querySelector('option[value=""]');
        if (allOption && !allOption.textContent.trim()) {
          allOption.textContent = "(wszystkie)";
        }
      }
      // The library renders filter controls without an accessible name.
      const control = input || select;
      if (control) {
        const header = th.closest("thead").rows[0].cells[th.cellIndex];
        control.setAttribute("aria-label", header.textContent.trim());
      }
    });
  });
  // Initialize table
  AjaxDatatableViewUtils.initialize_table(
    table1,
    "/porady/advice_table_ajax_data/",
    {
      // extra_options (example)
      processing: true,
      serverSide: true,
      autoWidth: true,
      full_row_select: false,
      a11y_mode: document.documentElement.dataset.uiMode === "wcag",
      // Group the length selector/search box, and the info/paging controls,
      // each into one row (default dom string stacks every feature separately).
      dom: '<"toolbar"><"dt-top-row"lf>rt<"dt-bottom-row"ip>',
      scrollX: true,
      // searching: false,
      scrollY: maxHeight - 250,
      // TODO make fixedColumns working !!!
      // fixedColumns: {
      //     left: 1,
      //     // right: 1
      // }
      language: {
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
      },
    },
    {
      // extra_data
      helped_yes: function () {
        return document.querySelector("input[name='check_helped_yes']").checked
          ? 1
          : 0;
      },
      helped_no: function () {
        return document.querySelector("input[name='check_helped_no']").checked
          ? 1
          : 0;
      },
      helped_blank: function () {
        return document.querySelector("input[name='check_helped_blank']")
          .checked
          ? 1
          : 0;
      },
      visible_yes: function () {
        return document.querySelector("input[name='check_visible_yes']").checked
          ? 1
          : 0;
      },
      visible_no: function () {
        return document.querySelector("input[name='check_visible_no']").checked
          ? 1
          : 0;
      },
      interesting_case_yes: function () {
        return document.querySelector(
          "input[name='check_interesting_case_yes']",
        ).checked
          ? 1
          : 0;
      },
      interesting_case_no: function () {
        return document.querySelector("input[name='check_interesting_case_no']")
          .checked
          ? 1
          : 0;
      },
      for_knowledge_base_yes: function () {
        return document.querySelector(
          "input[name='check_for_knowledge_base_yes']",
        ).checked
          ? 1
          : 0;
      },
      for_knowledge_base_no: function () {
        return document.querySelector(
          "input[name='check_for_knowledge_base_no']",
        ).checked
          ? 1
          : 0;
      },
      has_ai_tag_suggestion_yes: function () {
        return document.querySelector(
          "input[name='check_has_ai_tag_suggestion_yes']",
        ).checked
          ? 1
          : 0;
      },
      has_ai_tag_suggestion_no: function () {
        return document.querySelector(
          "input[name='check_has_ai_tag_suggestion_no']",
        ).checked
          ? 1
          : 0;
      },
      has_ai_tag_suggestion_to_review_yes: function () {
        return document.querySelector(
          "input[name='check_has_ai_tag_suggestion_to_review_yes']",
        ).checked
          ? 1
          : 0;
      },
      has_ai_tag_suggestion_to_review_no: function () {
        return document.querySelector(
          "input[name='check_has_ai_tag_suggestion_to_review_no']",
        ).checked
          ? 1
          : 0;
      },
    },
  );
  const filtersContainer = document.querySelector(".filters");
  if (filtersContainer) {
    filtersContainer.addEventListener("change", function () {
      AjaxDatatableViewUtils.redraw_table(table1);
    });
  }
});
