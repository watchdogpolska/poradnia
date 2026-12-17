// Both versions show the same donation campaign and share its cookies, so a
// popup closed in one version must stay closed in the other. Which of the two
// campaigns is active depends on the date (see show_donate_popup).
const desktopPopup = "#popup-container, #alt-popup-container";
const desktopClose = "#donate-button, #alt-donate-button";
const mobilePopup = "dialog[data-donation]";

describe("donation popup", () => {
  it("closed in the mobile version stays closed in the desktop version", () => {
    cy.viewport(412, 915);
    cy.visit("/mobile/");
    cy.get(mobilePopup).should("be.visible");
    cy.get(mobilePopup).find("button").click();
    cy.get(mobilePopup).should("not.be.visible");

    cy.visit("/");
    cy.get(desktopPopup).should("exist").and("not.have.class", "show");
  });

  it("closed in the desktop version stays closed in the mobile version", () => {
    cy.viewport(1920, 1080);
    cy.visit("/");
    cy.get(desktopPopup).should("have.class", "show");
    cy.get(desktopClose).click();
    cy.get(desktopPopup).should("not.have.class", "show");

    cy.visit("/mobile/logowanie/");
    cy.get(mobilePopup).should("exist").and("not.be.visible");
  });
});
