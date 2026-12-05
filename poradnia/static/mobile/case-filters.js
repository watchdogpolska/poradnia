const results = document.querySelector("[data-case-results]");
let pending;

async function updateResults(url, addHistoryEntry) {
  pending?.abort();
  const request = new AbortController();
  pending = request;
  results.setAttribute("aria-busy", "true");

  try {
    const response = await fetch(url, { signal: request.signal });
    if (!response.ok || response.redirected)
      throw new Error("Cannot update case results");
    const page = new DOMParser().parseFromString(
      await response.text(),
      "text/html",
    );
    const updated = page.querySelector("[data-case-results]");
    if (!updated) throw new Error("Missing case results");
    if (request.signal.aborted) return;

    // The server renders pagination and links with the current filter and sort values.
    const focusSort = document.activeElement.matches(".mobile-case-sort");
    updated.querySelector("[data-case-filters]").open = results.querySelector(
      "[data-case-filters]",
    ).open;
    if (addHistoryEntry) history.pushState(null, "", url);
    results.replaceChildren(...updated.childNodes);
    if (focusSort)
      results.querySelector(".mobile-case-sort").focus({ preventScroll: true });
  } catch {
    if (!request.signal.aborted) location.assign(url);
  } finally {
    if (pending === request) {
      pending = null;
      results.removeAttribute("aria-busy");
    }
  }
}

results.addEventListener("submit", (event) => {
  const filters = event.target.closest("[data-case-filters]");
  if (filters) filters.open = false;
});

results.addEventListener("click", (event) => {
  if (event.target.closest("[data-clear-filters]")) {
    results.querySelector("[data-case-filters]").open = false;
  }

  const sort = event.target.closest(".mobile-case-sort");
  if (
    !sort ||
    event.defaultPrevented ||
    event.button !== 0 ||
    event.metaKey ||
    event.ctrlKey ||
    event.shiftKey ||
    event.altKey
  )
    return;
  event.preventDefault();
  updateResults(sort.href, true);
});

window.addEventListener("popstate", () => updateResults(location.href, false));
