// Wait for the next request of a table, aliased as "dtAjax", and check the
// values sent to the server. The request body is form-encoded, so all values
// are strings.
const expectTableRequest = (cy) => (expected) =>
  cy.wait("@dtAjax").then(({ request }) => {
    const params = new URLSearchParams(request.body);
    Object.entries(expected).forEach(([name, value]) => {
      expect(params.get(name), name).to.eq(value);
    });
  });

module.exports = { expectTableRequest };
