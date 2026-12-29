AjaxDatatableViewUtils.init({
  search_icon_html: '<i class="fas fa-magnifying-glass"></i>',
  language: {},
  fn_daterange_widget_initialize: function (
    tableEl,
    data,
    api,
    extraFilterState,
  ) {
    var wrapper = tableEl.closest(".dt-container");
    var toolbar = wrapper.querySelector(".toolbar");
    toolbar.innerHTML =
      '<div class="daterange" style="float: left; margin-right: 6px;">' +
      '<span class="from"><label for="daterange_from">Czas od</label>: ' +
      '<input type="date" id="daterange_from" class="date_from datepicker"></span>' +
      '<span class="to"><label for="daterange_to">&nbsp do</label>: ' +
      '<input type="date" id="daterange_to" class="date_to datepicker"></span>' +
      "</div>";
    toolbar.addEventListener("change", function (event) {
      if (!event.target.matches(".date_from, .date_to")) return;
      // Annotate table with values retrieved from date widgets
      extraFilterState.date_from = wrapper.querySelector(".date_from").value;
      extraFilterState.date_to = wrapper.querySelector(".date_to").value;
      // Redraw table
      api.draw();
    });
  },
});

initDatatable("events", "/wydarzenia/events_table_ajax_data/");
