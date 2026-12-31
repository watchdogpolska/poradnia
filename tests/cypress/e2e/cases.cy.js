const { register, login, logout } = require("../testing/auth");
const {
  addSuperUserPrivileges,
  createCourt,
  createAdministrativeDivisionCategory,
  createAdministrativeDivisionUnit,
} = require("../testing/management");
const {
  submitAdviceForm,
  submitCaseForm,
  submitCourtCaseForm,
  submitLetterForm,
  submitTinymceLetterForm,
  submitEventForm,
} = require("../testing/forms");
const { expectTableRequest } = require("../testing/datatables");
const Case = require("../testing/case");
const Letter = require("../testing/letter");
const User = require("../testing/user");
const Advice = require("../testing/advice");
const AdministrativeDivisionUnit = require("../testing/administrative-division-unit");

describe("cases", () => {
  beforeEach(() => {
    cy.task("db:clear");
    cy.viewport(1920, 1080);
  });

  it("user can open a new case, staff can act on it", () => {
    // Create user accounts.
    const userRequester = User.fromId("requester");
    const userStaff = User.fromId("staff");
    const datetime = {
      year: 2020,
      month: "January",
      day: 1,
      hour: 12,
      minute: 30,
    };
    // `case` is a reserved keyword.
    const case_ = { attachment: "text_file1.txt", ...Case.fromId("case") };
    const letter = {
      attachment: "text_file2.txt",
      ...Letter.fromId("letter"),
    };
    const event = {
      text: "event-text",
      datetime,
    };
    const court = { id: 1, name: "court-name" };
    const courtCase = {
      court: court.name,
      signature: "court-case-signature",
    };
    const administrativeDivisionCategory = {
      id: 1,
      name: "admin-category",
      level: 3,
    };
    const [administrativeDivisionUnit] =
      AdministrativeDivisionUnit.batchFromIds(
        ["admin-division"],
        administrativeDivisionCategory,
      );
    const advice = {
      datetime,
      solved: 1,
      administrativeDivision: administrativeDivisionUnit.name,
      adviceAuthor: userStaff,
      ...Advice.fromId("advice"),
    };

    for (const user of [userRequester, userStaff]) {
      register(cy)(user);
      logout(cy)();
    }

    // Test specific db setup.
    addSuperUserPrivileges(cy)(userStaff);
    createCourt(cy)(court);
    createAdministrativeDivisionCategory(cy)(administrativeDivisionCategory);
    createAdministrativeDivisionUnit(cy)(administrativeDivisionUnit);

    // Open a case as a non-staff user.
    login(cy)(userRequester);

    cy.visit("/");
    cy.closeDonatePopup(); // Ensure no popup is blocking
    cy.contains("Nowa sprawa").click();

    // Fill the case form.
    cy.contains("form", "Treść").within(($form) => {
      submitCaseForm(cy)($form, case_);
    });

    // Filename should be displayed on the attachments list.
    cy.contains("text_file1.txt");

    // Validate that the case has been registered and is visible.
    cy.contains("Wykaz spraw").click();
    cy.contains(case_.title);

    logout(cy)();

    // Handle the case as staff.
    login(cy)(userStaff);
    cy.visit("/");
    cy.closeDonatePopup(); // Ensure no popup is blocking
    cy.contains("Wykaz spraw").click();
    cy.contains(case_.title).click();

    // Get the attachment link and try to open it.
    // Downloading the file must be done by a task, rather than by the browser, to avoid crossing the web app's boundary.
    // It's discouraged to do it in cypress.
    // TODO: Discovery how to handle when attachment link started check permission
    // cy.contains("a", case_.attachment)
    //   .click()
    //   .location()
    //   .should((loc) => {
    //     expect(loc.pathname.toString()).to.contain('text_file1.txt');
    //     return loc.pathname.toString()
    //   })
    //   .then((href) =>
    //     cy
    //       .task("fetch:get", Cypress.config("baseUrl") + href)
    //       .then((content) => {
    //         expect(content).to.contain("text_file1.txt content");
    //       })
    //   );

    // Respond with a letter.
    //
    // TODO adapt the test to the tinymce widget
    // TODO implement proper submitTinymceLetterForm in forms.js
    //
    cy.contains("form", "Przedmiot").within(($form) => {
      submitTinymceLetterForm(cy)($form, letter);
    });

    // Add an event.
    cy.contains("Wydarzenie").click();
    cy.contains("form", "Czas").within(($form) => {
      submitEventForm(cy)($form, event);
    });

    // Add a court case.
    cy.contains("Sprawa sądowa").click();
    cy.contains("form", "Sąd").within(($form) => {
      submitCourtCaseForm(cy)($form, courtCase);
    });

    // Add an advice.
    cy.contains(".card", "Dane statystyczne").contains("Otaguj sprawę").click();
    cy.contains("form", "Dane statystyczne").within(($form) => {
      submitAdviceForm(cy)($form, advice);
    });

    logout(cy)();

    // Log as the requester again. Check if the letter is accessible.
    login(cy)(userRequester);
    cy.visit("/");

    cy.contains("Wykaz spraw").click();
    cy.contains(case_.title).click();
    //
    // TODO update submitTinymceLetterForm with proper content insert method
    //      and restore the below test
    //cy.contains(letter.content);

    // Fetch the attachment.
    // TODO: Discovery how to handle when attachment link started check permission
    // cy.contains("a", letter.attachment)
    //   .invoke("attr", "href")
    //   .then((href) =>
    //     cy
    //       .task("fetch:get", Cypress.config("baseUrl") + href)
    //       .then((content) => {
    //         expect(content).to.contain("text_file2.txt content");
    //       })
    //   );
  });

  it("staff can search for a case", () => {
    const user = User.fromId("testUser");
    register(cy)(user);
    addSuperUserPrivileges(cy)(user);

    // Create a few cases.
    const cases = ["caseA", "caseB", "caseC"].map(Case.fromId);
    const caseA = cases[0];

    for (const case_ of cases) {
      cy.contains("Nowa sprawa").click();

      // Fill the case form.
      cy.contains("form", "Treść").within(($form) => {
        submitCaseForm(cy)($form, case_);
      });
    }

    // Find a case by title, using the simple search form.
    cy.closeDonatePopup(); // Ensure no popup is blocking
    cy.contains("Wyszukaj").click();
    cy.get('input[type="search"]').clear().type("caseA");
    cy.contains("a", caseA.title).click();
    cy.contains(caseA.content);

    // Find a case by title, using the rich form.
    // Filter both by case title and client username.
    cy.contains("Wykaz spraw").click();
    // There's two sections with the text "Przedmiot".
    // Select the one with an input field.
    cy.contains("div", "Przedmiot")
      .filter(":has(input)")
      .within(($div) => {
        cy.get('input[type="text"]').clear().type("caseA");
      });
    cy.contains("div", "Klient").within(($div) => {
      // This block uses a dal_alight autocomplete widget (`<autocomplete-select>`).
      // Type the user's last name into its search input.
      // There should be a suggestion with the user's full name.
      //
      // Filtering is not immediate, hence `wait`. Unlike Select2, dal_alight
      // doesn't auto-highlight the top result, so an explicit ArrowDown is
      // needed before Enter to select it.
      //
      // NOTE: it may be tempting to make the test case click on a suggestion, instead of using Enter, but the widget
      // attaches the dropdown outside of the selected div. It is possible to do it the other way around, but this
      // solution is simpler.
      cy.get("autocomplete-select-input input")
        .click()
        .clear()
        .type(user.lastName)
        .wait(500)
        .type("{downarrow}{enter}");
    });

    cy.contains("Zastosuj filtr").click();
    cy.contains(caseA.title).click();
    cy.contains(caseA.content);
  });

  it("filter toggles trigger a DataTables reload on /sprawy/table/", () => {
    const user = User.fromId("testUser");
    register(cy)(user);
    addSuperUserPrivileges(cy)(user);

    // Seed one case so the table is non-empty.
    const case_ = Case.fromId("caseA");
    cy.contains("Nowa sprawa").click();
    cy.contains("form", "Treść").within(($form) => {
      submitCaseForm(cy)($form, case_);
    });

    cy.closeDonatePopup();
    // django-ajax-datatable posts to this path (no query string) — use
    // pathname so the intercept catches any method without needing a
    // wildcard that minimatch won't match against an empty suffix.
    cy.intercept({ pathname: "/sprawy/case_table_ajax_data/" }).as("dtAjax");
    cy.visit("/sprawy/table/");

    // On page arrival the table asks for its columns first, then for the rows.
    // Closed cases are off by default.
    cy.wait("@dtAjax");
    expectTableRequest(cy)({
      status_free: "1",
      status_assigned: "1",
      status_closed: "0",
      involved_staff_filter: "None",
    });

    // Each filter change must fire the DataTables ajax endpoint via the
    // native `change` listener on `.filters`, with the new values.
    cy.get('input[name="check_status_free"]').uncheck();
    expectTableRequest(cy)({ status_free: "0", status_assigned: "1" });

    cy.get('input[name="check_status_free"]').check();
    expectTableRequest(cy)({ status_free: "1", status_assigned: "1" });

    // The author of the case is on the list, as they are staff now.
    cy.get('select[name="involved_staff_select"] option')
      .should("have.length", 2)
      .last()
      .invoke("val")
      .then((userId) => {
        cy.get('select[name="involved_staff_select"]').select(userId);
        expectTableRequest(cy)({ involved_staff_filter: userId });
      });
  });
});
