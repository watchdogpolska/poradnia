const { register, login, logout } = require("../testing/auth");
const {
  addSuperUserPrivileges,
  createCourt,
  createAdministrativeDivisionCategory,
  createAdministrativeDivisionUnit,
  createAdviceArea,
  createAdviceIssue,
  createAdviceScope,
  createInstitutionKind,
  createPersonKind,
} = require("../testing/management");
const {
  submitAdviceForm,
  submitAdviceFilterForm,
  submitCaseForm,
  submitCourtCaseForm,
  submitLetterForm,
  submitEventForm,
  selectAutocompleteOptionContaining,
} = require("../testing/forms");
const Case = require("../testing/case");
const Letter = require("../testing/letter");
const { expectTableRequest } = require("../testing/datatables");
const User = require("../testing/user");
const Advice = require("../testing/advice");
const AdministrativeDivisionUnit = require("../testing/administrative-division-unit");

describe("advices", () => {
  beforeEach(() => {
    cy.task("db:clear");
    cy.viewport(1920, 1080);
  });

  it("date can be picked from the calendar and corrected by hand", () => {
    const user = User.fromId("staff");
    register(cy)(user);
    addSuperUserPrivileges(cy)(user);
    cy.closeDonatePopup();
    cy.visit("/porady/nowa/");

    cy.get('input[name="grant_on"]').as("field").clear();
    cy.get("@field").type("05.03.2026 14:07");
    // The calendar opens on the typed date, whatever the browser language.
    cy.get(".vc[data-vc-input]").should("be.visible").contains("Marzec");
    cy.get('.vc[data-vc-input] [aria-label="20 marca 2026"]').click();
    cy.get("@field").should("have.value", "20.03.2026 14:07");
    // The focus stays in the calendar, so a screen reader reads this instead.
    cy.get(".datetime-picker [role=status]").as("status");
    cy.get("@status").should("contain.text", ": 20.03.2026 14:07");
    cy.get('.vc[data-vc-input] input[name="hour"]').clear().type("9{enter}");
    cy.get("@field").should("have.value", "20.03.2026 09:07");

    // Months have full Polish names, the same as a screen reader says.
    cy.get('.vc[data-vc-input] [data-vc="month"]').click();
    cy.get(".vc[data-vc-input]").contains("button", "Październik").click();
    cy.get(".vc[data-vc-input]").contains("Październik");
    cy.get("@status").should("have.text", "październik 2026");
    cy.get('.vc[data-vc-input] [aria-label="20 października 2026"]').click();
    cy.get("@field").should("have.value", "20.10.2026 09:07");

    // Outside the calendar it closes, and the button opens it again.
    cy.get('input[name="subject"]').click();
    cy.get(".vc[data-vc-input]").should("not.be.visible");
    cy.get('[aria-label="Otwórz kalendarz"]').click();
    cy.focused().should("have.attr", "aria-label", "20 października 2026");
  });

  it("staff can search for an advice", () => {
    const datetime = "01.01.2020 12:30";

    // Teryt.
    const administrativeDivisionCategory = {
      id: 1,
      name: "admin-category",
      level: 3,
    };
    const administrativeDivisionUnits = AdministrativeDivisionUnit.batchFromIds(
      ["adminDivisionA", "adminDivisionB", "adminDivisionC"],
      administrativeDivisionCategory,
    );

    // Advice metadata.
    const adviceAreas = ["adviceAreaA", "adviceAreaB", "adviceAreaC"].map(
      (name) => ({ name }),
    );
    const adviceIssues = ["adviceIssueA", "adviceIssueB", "adviceIssueC"].map(
      (name) => ({ name }),
    );
    // Default flags on both sides, so all issues/areas match this scope.
    const adviceScope = { name: "adviceScopeA" };
    const personKind = { name: "personKindA" };
    const institutionKind = { name: "institutionKindA" };

    const user = User.fromId("testUser");
    register(cy)(user);

    // Test specific db setup.
    addSuperUserPrivileges(cy)(user);
    createAdministrativeDivisionCategory(cy)(administrativeDivisionCategory);
    administrativeDivisionUnits.forEach((adminUnit) => {
      createAdministrativeDivisionUnit(cy)(adminUnit);
    });
    adviceAreas.forEach((adviceArea) => {
      createAdviceArea(cy)(adviceArea);
    });
    adviceIssues.forEach((adviceIssue) => {
      createAdviceIssue(cy)(adviceIssue);
    });
    createAdviceScope(cy)(adviceScope);
    createPersonKind(cy)(personKind);
    createInstitutionKind(cy)(institutionKind);

    // Create a few cases.
    const cases = ["caseA", "caseB", "caseC"].map(Case.fromId);

    for (const case_ of cases) {
      cy.contains("Nowa sprawa").click();

      // Fill the case form.
      cy.contains("form", "Treść").within(($form) => {
        submitCaseForm(cy)($form, case_);
      });
    }

    // Create a few advices.
    const advices = [
      {
        case: cases[0],
        datetime,
        solved: 1,
        administrativeDivision: administrativeDivisionUnits[0].name,
        adviceScope,
        adviceArea: adviceAreas[0],
        adviceIssue: adviceIssues[0],
        personKind,
        institutionKind,
        adviceAuthor: user,
        ...Advice.fromId("adviceA"),
      },

      {
        case: cases[1],
        datetime,
        solved: 1,
        administrativeDivision: administrativeDivisionUnits[1].name,
        adviceScope,
        adviceArea: adviceAreas[1],
        adviceIssue: adviceIssues[1],
        personKind,
        institutionKind,
        adviceAuthor: user,
        ...Advice.fromId("adviceB"),
      },

      {
        case: cases[2],
        datetime,
        solved: 0,
        administrativeDivision: administrativeDivisionUnits[2].name,
        adviceScope,
        adviceArea: adviceAreas[2],
        adviceIssue: adviceIssues[2],
        personKind,
        institutionKind,
        adviceAuthor: user,
        ...Advice.fromId("adviceC"),
      },
    ];

    // For each advice, find its related case by title and fill an advice form.
    for (const advice of advices) {
      cy.contains("Wyszukaj").click();
      cy.get('input[type="search"]').clear().type(advice.case.title);
      cy.contains("a", advice.case.title).click();

      // Add an advice.
      cy.contains(".card", "Dane statystyczne")
        .contains("Otaguj sprawę")
        .click();
      cy.contains("form", "Dane statystyczne").within(($form) => {
        submitAdviceForm(cy)($form, advice);
      });
    }

    // Search for advices using the rich form with filters.
    // cy.contains("Rejestr porad").click(); // GH #1310
    cy.contains("Rejestr tagów").click();

    // This function is expected to be executed on the advice form.
    // For each expected advice, validate that its subject is visible.
    // For all remaining advices - validate that its subject is not visible.
    const validateContainsOnly = (expectedAdvices) => {
      const notExpectedAdvices = advices.filter(
        (advice) => !expectedAdvices.includes(advice),
      );
      expectedAdvices.forEach((advice) => cy.contains(advice.subject));
      notExpectedAdvices.forEach((advice) =>
        cy.contains(advice.subject).should("not.exist"),
      );
    };

    // Initially, all advices should be visible.
    validateContainsOnly(advices);

    // Filter with default values.
    // This step tests the form filling function, to some extent.
    cy.get("form")
      .filter(':has(input[value="Zastosuj filtr"])')
      .within(($form) => {
        submitAdviceFilterForm(cy)($form, {});
      });
    validateContainsOnly(advices);

    // Filtering by whether a case has been marked as solved.
    // The simplest filter there is.
    cy.get("form")
      .filter(':has(input[value="Zastosuj filtr"])')
      .within(($form) => {
        submitAdviceFilterForm(cy)($form, { solved: true });
      });
    validateContainsOnly([advices[0], advices[1]]);

    // Disable the previous filter and set new fields.
    // Test a combination of multiple filters.
    cy.get("form")
      .filter(':has(input[value="Zastosuj filtr"])')
      .within(($form) => {
        submitAdviceFilterForm(cy)($form, {
          administrativeDivisions: [
            administrativeDivisionUnits[0],
            administrativeDivisionUnits[1],
          ],
          subject: "advice", // Non null, but matches all advices.
        });
      });
    validateContainsOnly([advices[0], advices[1]]);

    // Another combination - multiselect by adviceArea and adviceIssue.
    cy.get("form")
      .filter(':has(input[value="Zastosuj filtr"])')
      .within(($form) => {
        submitAdviceFilterForm(cy)($form, {
          adviceAreas: [adviceAreas[0], adviceAreas[1]],
          adviceIssues: [adviceIssues[1], adviceIssues[2]],
        });
      });
    validateContainsOnly([advices[1]]);
  });

  it("filter toggles trigger a DataTables reload on /porady/table/", () => {
    const user = User.fromId("testUser");
    register(cy)(user);
    addSuperUserPrivileges(cy)(user);

    cy.closeDonatePopup();
    cy.intercept({ pathname: "/porady/advice_table_ajax_data/" }).as("dtAjax");
    cy.visit("/porady/table/");

    // On page arrival the table asks for its columns first, then for the rows.
    cy.wait("@dtAjax");
    expectTableRequest(cy)({ helped_yes: "1", helped_no: "1" });

    // Each filter change must fire the DataTables ajax endpoint via the
    // native `change` listener on `.filters`, with the new values.
    cy.get('input[name="check_helped_yes"]').uncheck();
    expectTableRequest(cy)({ helped_yes: "0", helped_no: "1" });

    cy.get('input[name="check_helped_yes"]').check();
    expectTableRequest(cy)({ helped_yes: "1", helped_no: "1" });
  });

  it("advice form limits issues to the scope and clears them on scope change", () => {
    const user = User.fromId("testUser");
    register(cy)(user);
    addSuperUserPrivileges(cy)(user);

    const slappFlags = { is_dip: 0, is_slapp: 1 };
    createAdviceScope(cy)({ name: "scopeDip" });
    createAdviceScope(cy)({ name: "scopeSlapp", ...slappFlags });
    createAdviceIssue(cy)({ name: "issueDip" });
    createAdviceIssue(cy)({ name: "issueSlapp", ...slappFlags });

    cy.closeDonatePopup();
    cy.visit("/porady/nowa/");

    const issuesField = () => cy.get("#div_id_issues");

    // No scope selected: the issue autocomplete offers nothing.
    issuesField().within(() => {
      cy.get("autocomplete-select-input input")
        .click()
        .type("issue")
        .wait(1000);
      cy.contains("issueDip").should("not.exist");
    });

    cy.get("#div_id_scope").find("select").select("scopeDip");
    issuesField().within(() => {
      cy.get("autocomplete-select-input input")
        .clear()
        .type("issue")
        .wait(1000);
      cy.contains("issueSlapp").should("not.exist");
      selectAutocompleteOptionContaining("issueDip");
      cy.get("[slot=deck]").should("contain", "issueDip");
    });

    // Switching scope clears the selection and announces it.
    cy.get("#div_id_scope").find("select").select("scopeSlapp");
    issuesField().find("[slot=deck] [data-value]").should("not.exist");
    cy.get("#advice-scope-status").should("contain", "wyczyszczone");
  });
});
