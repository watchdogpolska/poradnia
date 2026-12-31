// Calendar for the text fields of DateTimePickerInput (poradnia/utils/widgets.py).
// The field stays a plain text field: the calendar only reads and writes its text.
(() => {
  const { Calendar, time } = window.VanillaCalendarPro;

  const PATTERN =
    /^\s*(\d{1,2})\.(\d{1,2})\.(\d{4})(?:\s+(\d{1,2}):(\d{2})(?::\d{2})?)?\s*$/;

  // "31.12.2026 14:30" -> { date: "2026-12-31", time: "14:30" }, or null.
  function parse(text) {
    const match = PATTERN.exec(text);
    if (!match) return null;
    const [day, month, year, hour, minute] = match
      .slice(1)
      .map((part) => Number(part || 0));
    const date = new Date(year, month - 1, day);
    if (date.getMonth() !== month - 1 || hour > 23 || minute > 59) return null;
    const pad = (number) => String(number).padStart(2, "0");
    return {
      date: `${year}-${pad(month)}-${pad(day)}`,
      time: `${pad(hour)}:${pad(minute)}`,
    };
  }

  function setUp(input) {
    const options = JSON.parse(input.dataset.datetimePicker);
    let focusCalendar = false;
    let justClosed = false;

    const button = document.createElement("button");
    button.type = "button";
    button.className = "btn btn-outline-secondary";
    button.setAttribute("aria-label", options.open);
    button.innerHTML =
      '<span class="fas fa-calendar-days" aria-hidden="true"></span>';
    const group = document.createElement("div");
    group.className = "input-group datetime-picker";
    input.replaceWith(group);
    group.append(input, button);

    // Choosing a day or changing the month does not move the focus, so a screen
    // reader would say nothing. It reads the text of this element.
    const status = document.createElement("div");
    status.className = "visually-hidden";
    status.setAttribute("role", "status");
    const label = input.labels[0]?.firstChild?.textContent.trim() ?? "";
    let announcement;
    const announce = (text) => {
      clearTimeout(announcement);
      // Said at once, while the calendar is being redrawn, it is usually lost.
      announcement = setTimeout(() => (status.textContent = text), 300);
    };
    const announceMonth = (self) => {
      const { selectedYear, selectedMonth } = self.context;
      const date = new Date(selectedYear, selectedMonth);
      announce(
        date.toLocaleDateString("pl-PL", { month: "long", year: "numeric" }),
      );
    };

    const getSelection = () => {
      const value = parse(input.value);
      if (!value || value.date < options.min || value.date > options.max) {
        return { selectedDates: [] };
      }
      const [year, month] = value.date.split("-").map(Number);
      return {
        selectedDates: [value.date],
        selectedMonth: month - 1,
        selectedYear: year,
        selectedTime: value.time,
      };
    };

    const write = (self) => {
      const [date] = self.context.selectedDates;
      if (!date) return;
      const [year, month, day] = date.split("-");
      const { selectedHours, selectedMinutes } = self.context;
      const isNewDay = parse(input.value)?.date !== date;
      input.value = `${day}.${month}.${year} ${selectedHours}:${selectedMinutes}`;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      if (isNewDay) announce(`${label}: ${input.value}`);
    };

    const calendar = new Calendar(input, {
      extensions: [time],
      inputMode: true,
      // Moving through the form with Tab should not cover it with the calendar.
      openOnFocus: false,
      positionToInput: "auto",
      locale: "pl-PL",
      firstWeekday: 1,
      selectedTheme: "light",
      selectionTimeMode: 24,
      enableDateToggle: false,
      dateMin: options.min,
      dateMax: options.max,
      labels: options.labels,
      onChangeToInput: write,
      onClickArrow: announceMonth,
      onClickMonth: announceMonth,
      onClickYear: announceMonth,
      // The name read by a screen reader is the full one, so show the same.
      onCreateMonthEls: (self, element) => {
        const button = element.querySelector("button") ?? element;
        button.textContent = button.getAttribute("aria-label");
      },
      onShow: (self) => {
        clearTimeout(announcement);
        status.textContent = "";
        group.append(status);
        if (!focusCalendar) return;
        focusCalendar = false;
        self.context.mainElement
          .querySelector('[data-vc-date-btn][tabindex="0"]')
          ?.focus();
      },
      onHide: () => {
        justClosed = true;
        setTimeout(() => (justClosed = false));
      },
    });

    const isOpen = () => Boolean(calendar.context.isShowInInputMode);
    const readField = () => {
      if (calendar.context.inputModeInit) {
        calendar.set(getSelection(), {
          dates: true,
          month: true,
          year: true,
          time: true,
        });
      } else {
        // The calendar is only built on the first opening, from these options.
        Object.assign(calendar, getSelection());
      }
    };
    // The library opens the calendar on a click in the field.
    const openAndFocus = () => {
      focusCalendar = true;
      input.click();
    };

    input.addEventListener(
      "click",
      () => {
        if (!isOpen()) readField();
      },
      { capture: true },
    );
    input.addEventListener("input", () => {
      if (isOpen() && parse(input.value)) readField();
    });
    input.addEventListener(
      "keydown",
      (event) => {
        if (event.key === "ArrowDown" && !isOpen()) {
          event.preventDefault();
          openAndFocus();
        } else if (["ArrowLeft", "ArrowRight", "ArrowUp"].includes(event.key)) {
          // The library would move the focus to the calendar, so these keys could
          // not be used to correct the text.
          event.stopImmediatePropagation();
        }
      },
      { capture: true },
    );
    // A click outside the calendar closes it before this runs.
    button.addEventListener("click", () => {
      if (!justClosed) openAndFocus();
    });

    calendar.init();
  }

  const setUpAll = () =>
    document.querySelectorAll("[data-datetime-picker]").forEach(setUp);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", setUpAll);
  } else {
    setUpAll();
  }
})();
