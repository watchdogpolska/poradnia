initDatatable("advices", "/porady/advice_table_ajax_data/", {
  onFilterCell: (cell) => {
    const select = cell.querySelector("select");
    if (!select) return;
    select.style.boxSizing = "border-box";
    select.style.width = "100%";
    // The library's "no filter" option is blank; next to the "(brak)"
    // options that reads as "empty value", so label it explicitly.
    const allOption = select.querySelector('option[value=""]');
    if (allOption && !allOption.textContent.trim()) {
      allOption.textContent = "(wszystkie)";
    }
  },
});
