const dialog = document.querySelector("[data-donation]");
const { dismissCookie, donatedCookie } = dialog.dataset;
const cookies = new Set(
  document.cookie.split(";").map((cookie) => cookie.trim().split("=")[0]),
);

if (!cookies.has(dismissCookie) && !cookies.has(donatedCookie)) {
  dialog.addEventListener(
    "close",
    () => {
      const alreadyDonated = dialog.querySelector("[data-already-donated]");
      if (alreadyDonated?.checked) {
        document.cookie = `${donatedCookie}=true; Max-Age=5184000; Path=/; SameSite=Lax`;
      }
      document.cookie = `${dismissCookie}=true; Max-Age=86400; Path=/; SameSite=Lax`;
    },
    { once: true },
  );
  dialog.showModal();
}
