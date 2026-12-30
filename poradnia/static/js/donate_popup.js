// Both donate popups use this script. The template gives the id of the backdrop
// in data-donate-popup, the cookie that keeps the popup closed for a day in
// data-closed-cookie, and may have an "already donated" checkbox. The id of the
// checkbox is also the name of its cookie, kept for data-donated-days.
const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])';

function setUpDonatePopup(container) {
  const { donatePopup, closedCookie } = container.dataset;
  const backdrop = document.getElementById(donatePopup);
  const checkbox = container.querySelector("[data-donated-days]");

  const toggle = (shown) => {
    container.classList.toggle("show", shown);
    backdrop.classList.toggle("show", shown);
  };
  const close = () => {
    toggle(false);
    Cookies.set(closedCookie, "true", { expires: 1 });
  };

  container
    .querySelector(".donate-popup-close")
    .addEventListener("click", close);

  checkbox?.addEventListener("change", () => {
    if (checkbox.checked) {
      const expires = Number(checkbox.dataset.donatedDays);
      Cookies.set(checkbox.id, "true", { expires });
    } else {
      Cookies.remove(checkbox.id);
    }
  });

  // The backdrop only stops mouse clicks. Without this a keyboard user could
  // Tab past the popup into the content hidden behind it.
  document.addEventListener("keydown", (event) => {
    if (!container.classList.contains("show")) {
      return;
    }
    if (event.key === "Escape") {
      close();
      return;
    }
    if (event.key !== "Tab") {
      return;
    }

    const focusable = [...container.querySelectorAll(FOCUSABLE)];
    const first = focusable.at(0);
    const last = focusable.at(-1);
    const active = document.activeElement;

    if (event.shiftKey && active === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    } else if (!container.contains(active)) {
      event.preventDefault();
      first.focus();
    }
  });

  const donated = checkbox && Cookies.get(checkbox.id);
  if (!donated && !Cookies.get(closedCookie)) {
    toggle(true);
    container.focus();
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-donate-popup]").forEach(setUpDonatePopup);
});
