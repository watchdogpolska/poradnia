initDatatable("cases", "/sprawy/case_table_ajax_data/", {
  capWrapper: false,
  extraData: {
    involved_staff_filter: () =>
      document.querySelector("select[name='involved_staff_select']").value,
  },
});
