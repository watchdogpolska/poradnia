// Drafts can hold confidential legal questions, so they must not outlive the
// submission or be visible to the next person at the same computer.
["/listy/", "/mobile/nowa-sprawa/"].forEach((url) => {
  describe(`draft of a new case at ${url}`, () => {
    const subject = 'input[name$="-name"]';

    beforeEach(() => {
      cy.task("db:clear");
      cy.setCookie("popupShown", "true");
      cy.setCookie("altPopupShown", "true");
      cy.visit(url);
    });

    it("survives a reload and stays out of localStorage", () => {
      cy.get(subject).type("Confidential subject");
      cy.window().then((win) => {
        expect(JSON.stringify(win.localStorage)).not.to.contain("Confidential");
      });
      cy.reload();
      cy.get(subject).should("have.value", "Confidential subject");
    });

    it("stays when the form is rejected", () => {
      cy.get(subject).type("Confidential subject");
      cy.get("form[data-form-save]").invoke("attr", "novalidate", "novalidate");
      cy.get("form[data-form-save] [type=submit]").first().click();
      cy.get("form[data-form-save] .is-invalid").should("exist");
      cy.visit(url);
      cy.get(subject).should("have.value", "Confidential subject");
    });

    it("is removed after the case is sent", () => {
      cy.get(subject).type("Confidential subject");
      cy.get('textarea[name$="-text"]').type("Question");
      cy.get('input[name$="email_registration"]').type(
        `draft-${Date.now()}@example.com`,
      );
      cy.get('form[data-form-save] input[name$="giodo"]').check();
      cy.window().then((win) => {
        expect(JSON.stringify(win.sessionStorage)).to.contain("Confidential");
      });
      cy.get("form[data-form-save] [type=submit]").first().click();
      cy.get("form[data-form-save]").should("not.exist");
      cy.window().then((win) => {
        expect(JSON.stringify(win.sessionStorage)).not.to.contain(
          "Confidential",
        );
      });

      cy.visit(url);
      cy.get(subject).should("have.value", "");
    });
  });
});
